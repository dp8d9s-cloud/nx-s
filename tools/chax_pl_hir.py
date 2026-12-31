from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from chax_pl_capabilities import SAFE_TOKEN, CapabilityBinding, load_capability_bindings
from chax_pl_compiler import (
    ConstantIR,
    FunctionIR,
    IRInstruction,
    ModuleIR,
    PackageIR,
    compile_package_ir,
)
from chax_pl_data import TYPE_UTF8


U64_MAX = (1 << 64) - 1
SUPPORTED_ARG_TYPES = frozenset({"device_id", "registered_app_id"})
VALUE_KINDS = frozenset({"token", "u64"})
PREDICATES = frozenset({"none", "token_eq", "u64_lt"})
READ_LOGIC_OPERATORS = frozenset({"all", "any"})
MAX_READ_LOGIC_PREDICATES = 64
MAX_STRUCTURED_BINDINGS = 64


@dataclass(frozen=True)
class VerifiedReadHIR:
    namespace: int
    action: int
    args: Tuple[object, ...] = ()
    delta_key: str = ""
    value_kind: str = "token"
    predicate: str = "none"
    predicate_value: object | None = None
    failure_trap_code: int = 1


@dataclass(frozen=True)
class ReadLogicHIR:
    operator: str
    predicates: Tuple[VerifiedReadHIR, ...]


@dataclass(frozen=True)
class NamedReadHIR:
    name: str
    read: VerifiedReadHIR


@dataclass(frozen=True)
class StructuredProgramHIR:
    bindings: Tuple[NamedReadHIR, ...]
    condition_name: str
    then_name: str
    else_name: str


def _validate_u8(value: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFF:
        raise ValueError(f"{label} must be u8")


def _validate_u64(value: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= U64_MAX:
        raise ValueError(f"{label} must be u64")


def _validate_safe_token(value: object, label: str) -> str:
    if not isinstance(value, str) or SAFE_TOKEN.fullmatch(value) is None:
        raise ValueError(f"{label} must be SAFE_TOKEN")
    return value


def _binding_for(
    node: VerifiedReadHIR,
    registry_path: str | Path,
) -> CapabilityBinding:
    _validate_u8(node.namespace, "namespace")
    _validate_u8(node.action, "action")

    bindings = load_capability_bindings(registry_path)
    binding = bindings.get((node.namespace, node.action))
    if binding is None:
        raise ValueError("HIR capability not present in registry")
    if binding.effect != "read":
        raise ValueError("HIR VERIFIED_READ requires effect=read")
    if binding.result_contract is None:
        raise ValueError("HIR capability result contract missing")
    if 0 not in binding.result_contract.allowed_result_codes:
        raise ValueError("HIR VERIFIED_READ requires success result code 0")
    return binding


def _validate_args(node: VerifiedReadHIR, binding: CapabilityBinding) -> tuple[str, ...]:
    binding.validate_arity(len(node.args))
    if len(node.args) != len(binding.args):
        raise ValueError("HIR v0.1 requires explicit positional args")

    values: list[str] = []
    for index, (value, spec) in enumerate(zip(node.args, binding.args)):
        if spec.type_name not in SUPPORTED_ARG_TYPES:
            raise ValueError(f"unsupported HIR capability arg type {spec.type_name}")
        values.append(_validate_safe_token(value, f"arg[{index}]"))
    return tuple(values)


def _validate_node(
    node: VerifiedReadHIR,
    registry_path: str | Path,
) -> tuple[CapabilityBinding, tuple[str, ...]]:
    binding = _binding_for(node, registry_path)
    args = _validate_args(node, binding)

    if binding.result_contract is None:
        raise ValueError("HIR capability result contract missing")
    if node.delta_key not in binding.result_contract.delta_keys:
        raise ValueError("HIR delta_key not declared by result contract")

    if node.value_kind not in VALUE_KINDS:
        raise ValueError("unsupported HIR value_kind")
    if node.predicate not in PREDICATES:
        raise ValueError("unsupported HIR predicate")

    if node.predicate == "none":
        if node.predicate_value is not None:
            raise ValueError("predicate_value must be absent when predicate=none")
    elif node.predicate == "token_eq":
        if node.value_kind != "token":
            raise ValueError("token_eq requires value_kind=token")
        _validate_safe_token(node.predicate_value, "predicate_value")
    elif node.predicate == "u64_lt":
        if node.value_kind != "u64":
            raise ValueError("u64_lt requires value_kind=u64")
        _validate_u64(node.predicate_value, "predicate_value")

    _validate_u64(node.failure_trap_code, "failure_trap_code")
    return binding, args


def _lower_verified_read_function(
    node: VerifiedReadHIR,
    *,
    registry_path: str | Path,
    function_id: int,
    constant_id_start: int,
) -> tuple[FunctionIR, tuple[ConstantIR, ...], int]:
    _, args = _validate_node(node, registry_path)

    constants: list[ConstantIR] = []
    next_constant_id = constant_id_start

    def add_utf8(value: str) -> int:
        nonlocal next_constant_id
        constant_id = next_constant_id
        next_constant_id += 1
        constants.append(ConstantIR(constant_id, TYPE_UTF8, value))
        return constant_id

    arg_constant_ids = tuple(add_utf8(value) for value in args)
    delta_key_constant_id = add_utf8(node.delta_key)
    predicate_constant_id: int | None = None
    if node.predicate == "token_eq":
        predicate_constant_id = add_utf8(str(node.predicate_value))

    instructions: list[IRInstruction] = []

    # r0 holds the capability result. r1.. hold args if present. All compiler
    # temporaries are allocated monotonically so lowering is deterministic.
    result_reg = 0
    next_reg = 1

    arg_base = 0
    if arg_constant_ids:
        arg_base = next_reg
        for constant_id in arg_constant_ids:
            instructions.append(IRInstruction("LOAD_CONST", (next_reg, constant_id)))
            next_reg += 1

    instructions.append(
        IRInstruction(
            "CAP_CALL",
            (result_reg, node.namespace, node.action, arg_base, len(arg_constant_ids)),
        )
    )
    instructions.append(IRInstruction("VERIFY", (result_reg,)))

    code_reg = next_reg
    next_reg += 1
    zero_reg = next_reg
    next_reg += 1
    success_reg = next_reg
    next_reg += 1

    instructions.append(IRInstruction("RESULT_CODE", (code_reg, result_reg)))
    instructions.append(IRInstruction("U64_CONST", (zero_reg, 0)))
    instructions.append(IRInstruction("I64_EQ", (success_reg, code_reg, zero_reg)))

    jump_index = len(instructions)
    instructions.append(IRInstruction("JMP_IF", (success_reg, 0)))
    instructions.append(IRInstruction("TRAP", (node.failure_trap_code,)))
    success_target = len(instructions)
    instructions[jump_index] = IRInstruction("JMP_IF", (success_reg, success_target))

    raw_value_reg = next_reg
    next_reg += 1
    instructions.append(
        IRInstruction(
            "RESULT_DELTA_GET",
            (raw_value_reg, result_reg, delta_key_constant_id),
        )
    )

    scalar_reg = raw_value_reg
    if node.value_kind == "u64":
        scalar_reg = next_reg
        next_reg += 1
        instructions.append(IRInstruction("TOKEN_TO_U64", (scalar_reg, raw_value_reg)))

    return_reg = scalar_reg

    if node.predicate == "token_eq":
        assert predicate_constant_id is not None
        predicate_value_reg = next_reg
        next_reg += 1
        predicate_result_reg = next_reg
        next_reg += 1
        instructions.append(
            IRInstruction("LOAD_CONST", (predicate_value_reg, predicate_constant_id))
        )
        instructions.append(
            IRInstruction(
                "TOKEN_EQ",
                (predicate_result_reg, scalar_reg, predicate_value_reg),
            )
        )
        return_reg = predicate_result_reg

    elif node.predicate == "u64_lt":
        predicate_value_reg = next_reg
        next_reg += 1
        predicate_result_reg = next_reg
        next_reg += 1
        instructions.append(
            IRInstruction(
                "U64_CONST",
                (predicate_value_reg, int(node.predicate_value)),
            )
        )
        instructions.append(
            IRInstruction(
                "I64_LT",
                (predicate_result_reg, scalar_reg, predicate_value_reg),
            )
        )
        return_reg = predicate_result_reg

    instructions.append(IRInstruction("RET", (return_reg,)))

    return (
        FunctionIR(
            function_id=function_id,
            arg_count=0,
            register_count=next_reg,
            instructions=tuple(instructions),
        ),
        tuple(constants),
        next_constant_id,
    )


def lower_verified_read_to_package_ir(
    node: VerifiedReadHIR,
    *,
    registry_path: str | Path,
) -> PackageIR:
    function, constants, _ = _lower_verified_read_function(
        node,
        registry_path=registry_path,
        function_id=0,
        constant_id_start=1,
    )
    return PackageIR(
        module=ModuleIR(
            entry_function_id=0,
            functions=(function,),
        ),
        constants=constants,
    )


def compile_verified_read_hir(
    node: VerifiedReadHIR,
    *,
    registry_path: str | Path,
) -> bytes:
    return compile_package_ir(
        lower_verified_read_to_package_ir(node, registry_path=registry_path),
        registry_path=registry_path,
    )


def _validate_read_logic(node: ReadLogicHIR) -> None:
    if node.operator not in READ_LOGIC_OPERATORS:
        raise ValueError("unsupported HIR READ_LOGIC operator")
    if not 1 <= len(node.predicates) <= MAX_READ_LOGIC_PREDICATES:
        raise ValueError("HIR READ_LOGIC requires 1..64 predicates")
    for index, predicate in enumerate(node.predicates):
        if predicate.predicate == "none":
            raise ValueError(f"READ_LOGIC predicate[{index}] must return boolean")


def lower_read_logic_to_package_ir(
    node: ReadLogicHIR,
    *,
    registry_path: str | Path,
) -> PackageIR:
    _validate_read_logic(node)

    child_functions: list[FunctionIR] = []
    constants: list[ConstantIR] = []
    next_constant_id = 1

    for index, predicate in enumerate(node.predicates, start=1):
        function, child_constants, next_constant_id = _lower_verified_read_function(
            predicate,
            registry_path=registry_path,
            function_id=index,
            constant_id_start=next_constant_id,
        )
        child_functions.append(function)
        constants.extend(child_constants)

    main: list[IRInstruction] = []
    result_reg = 0

    if node.operator == "all":
        for function in child_functions:
            main.append(IRInstruction("CALL", (result_reg, function.function_id, 0, 0)))
            jump_index = len(main)
            main.append(IRInstruction("JMP_IF", (result_reg, 0)))
            main.append(IRInstruction("U64_CONST", (result_reg, 0)))
            main.append(IRInstruction("RET", (result_reg,)))
            continue_target = len(main)
            main[jump_index] = IRInstruction("JMP_IF", (result_reg, continue_target))

        main.append(IRInstruction("U64_CONST", (result_reg, 1)))
        main.append(IRInstruction("RET", (result_reg,)))

    else:  # any
        success_jumps: list[int] = []
        for function in child_functions:
            main.append(IRInstruction("CALL", (result_reg, function.function_id, 0, 0)))
            success_jumps.append(len(main))
            main.append(IRInstruction("JMP_IF", (result_reg, 0)))

        main.append(IRInstruction("U64_CONST", (result_reg, 0)))
        main.append(IRInstruction("RET", (result_reg,)))
        success_target = len(main)

        for jump_index in success_jumps:
            main[jump_index] = IRInstruction("JMP_IF", (result_reg, success_target))

        main.append(IRInstruction("U64_CONST", (result_reg, 1)))
        main.append(IRInstruction("RET", (result_reg,)))

    main_function = FunctionIR(
        function_id=0,
        arg_count=0,
        register_count=1,
        instructions=tuple(main),
    )

    return PackageIR(
        module=ModuleIR(
            entry_function_id=0,
            functions=(main_function, *child_functions),
        ),
        constants=tuple(constants),
    )


def compile_read_logic_hir(
    node: ReadLogicHIR,
    *,
    registry_path: str | Path,
) -> bytes:
    return compile_package_ir(
        lower_read_logic_to_package_ir(node, registry_path=registry_path),
        registry_path=registry_path,
    )


def _structured_result_kind(read: VerifiedReadHIR) -> str:
    if read.predicate != "none":
        return "bool"
    return read.value_kind


def _validate_structured_program(
    node: StructuredProgramHIR,
    registry_path: str | Path,
) -> tuple[dict[str, VerifiedReadHIR], dict[str, str]]:
    if not 1 <= len(node.bindings) <= MAX_STRUCTURED_BINDINGS:
        raise ValueError("HIR STRUCTURED_PROGRAM requires 1..64 bindings")

    reads: dict[str, VerifiedReadHIR] = {}
    kinds: dict[str, str] = {}

    for index, binding in enumerate(node.bindings):
        _validate_safe_token(binding.name, f"binding[{index}].name")
        if binding.name in reads:
            raise ValueError(f"duplicate HIR binding name {binding.name}")
        _validate_node(binding.read, registry_path)
        reads[binding.name] = binding.read
        kinds[binding.name] = _structured_result_kind(binding.read)

    for role, name in (
        ("condition_name", node.condition_name),
        ("then_name", node.then_name),
        ("else_name", node.else_name),
    ):
        _validate_safe_token(name, role)
        if name not in reads:
            raise ValueError(f"{role} references unknown binding")

    if kinds[node.condition_name] != "bool":
        raise ValueError("HIR STRUCTURED_PROGRAM condition must be boolean")
    if kinds[node.then_name] != kinds[node.else_name]:
        raise ValueError("HIR STRUCTURED_PROGRAM branch result kinds must match")

    return reads, kinds


def lower_structured_program_to_package_ir(
    node: StructuredProgramHIR,
    *,
    registry_path: str | Path,
) -> PackageIR:
    _validate_structured_program(node, registry_path)

    child_functions: list[FunctionIR] = []
    constants: list[ConstantIR] = []
    register_by_name: dict[str, int] = {}
    next_constant_id = 1

    for index, binding in enumerate(node.bindings, start=1):
        function, child_constants, next_constant_id = _lower_verified_read_function(
            binding.read,
            registry_path=registry_path,
            function_id=index,
            constant_id_start=next_constant_id,
        )
        child_functions.append(function)
        constants.extend(child_constants)
        register_by_name[binding.name] = index - 1

    main: list[IRInstruction] = []
    for binding, function in zip(node.bindings, child_functions):
        main.append(
            IRInstruction(
                "CALL",
                (register_by_name[binding.name], function.function_id, 0, 0),
            )
        )

    condition_reg = register_by_name[node.condition_name]
    then_reg = register_by_name[node.then_name]
    else_reg = register_by_name[node.else_name]

    jump_index = len(main)
    main.append(IRInstruction("JMP_IF", (condition_reg, 0)))
    main.append(IRInstruction("RET", (else_reg,)))
    then_target = len(main)
    main[jump_index] = IRInstruction("JMP_IF", (condition_reg, then_target))
    main.append(IRInstruction("RET", (then_reg,)))

    main_function = FunctionIR(
        function_id=0,
        arg_count=0,
        register_count=len(node.bindings),
        instructions=tuple(main),
    )

    return PackageIR(
        module=ModuleIR(
            entry_function_id=0,
            functions=(main_function, *child_functions),
        ),
        constants=tuple(constants),
    )


def compile_structured_program_hir(
    node: StructuredProgramHIR,
    *,
    registry_path: str | Path,
) -> bytes:
    return compile_package_ir(
        lower_structured_program_to_package_ir(node, registry_path=registry_path),
        registry_path=registry_path,
    )
