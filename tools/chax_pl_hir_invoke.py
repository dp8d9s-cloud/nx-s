from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from chax_pl_compiler import (
    ConstantIR,
    FunctionIR,
    IRInstruction,
    ModuleIR,
    PackageIR,
    compile_package_ir,
)
from chax_pl_data import TYPE_UTF8
from chax_pl_hir import (
    NamedReadHIR,
    _lower_verified_read_function,
    _validate_node,
    _validate_safe_token,
)
from chax_pl_hir_arith import (
    ARITH_DIV_ZERO_TRAP_CODE,
    ARITH_OPCODE,
    ARITH_RANGE_TRAP_CODE,
    MAX_VM_REGISTERS,
    ArithHIR,
    NamedLiteralHIR,
    _emit_trap_if_true,
    _emit_u64_upper_guard,
    _validate_arith,
    _validate_literal,
)
from chax_pl_hir_expr import (
    BoolExprHIR,
    CompareHIR,
    _emit_bool_logic,
    _validate_bool,
    _validate_compare,
)
from chax_pl_invocation import (
    InvocationArgSpec,
    InvocationSchema,
    SUPPORTED_INVOCATION_TYPES,
)


MAX_V08_PARAMETERS = 32
MAX_V08_READS = 64
MAX_V08_LITERALS = 64
MAX_V08_EXPRESSIONS = 128


@dataclass(frozen=True)
class NamedParameterHIR:
    name: str
    kind: str


V08ExpressionHIR = ArithHIR | CompareHIR | BoolExprHIR


@dataclass(frozen=True)
class ParameterizedProgramHIR:
    parameters: Tuple[NamedParameterHIR, ...]
    reads: Tuple[NamedReadHIR, ...]
    literals: Tuple[NamedLiteralHIR, ...]
    expressions: Tuple[V08ExpressionHIR, ...]
    condition_name: str
    then_name: str
    else_name: str


def invocation_schema_for(node: ParameterizedProgramHIR) -> InvocationSchema:
    return InvocationSchema(
        tuple(
            InvocationArgSpec(parameter.name, parameter.kind)
            for parameter in node.parameters
        )
    )


def result_kind_for_parameterized_program(
    node: ParameterizedProgramHIR,
    *,
    registry_path: str | Path,
) -> str:
    kinds = _validate_parameterized_program(node, registry_path)
    return kinds[node.then_name]


def _validate_parameterized_program(
    node: ParameterizedProgramHIR,
    registry_path: str | Path,
) -> dict[str, str]:
    if not 1 <= len(node.parameters) <= MAX_V08_PARAMETERS:
        raise ValueError("HIR v0.8 requires 1..32 parameters")
    if not 0 <= len(node.reads) <= MAX_V08_READS:
        raise ValueError("HIR v0.8 allows 0..64 reads")
    if not 0 <= len(node.literals) <= MAX_V08_LITERALS:
        raise ValueError("HIR v0.8 allows 0..64 literals")
    if not 1 <= len(node.expressions) <= MAX_V08_EXPRESSIONS:
        raise ValueError("HIR v0.8 requires 1..128 expressions")

    kinds: dict[str, str] = {}

    for index, parameter in enumerate(node.parameters):
        _validate_safe_token(parameter.name, f"parameter[{index}].name")
        if parameter.name in kinds:
            raise ValueError(f"duplicate HIR name {parameter.name}")
        if parameter.kind not in SUPPORTED_INVOCATION_TYPES:
            raise ValueError("unsupported invocation parameter type")
        kinds[parameter.name] = parameter.kind

    for index, binding in enumerate(node.reads):
        _validate_safe_token(binding.name, f"read[{index}].name")
        if binding.name in kinds:
            raise ValueError(f"duplicate HIR name {binding.name}")
        _validate_node(binding.read, registry_path)
        if binding.read.predicate != "none":
            raise ValueError("v0.8 read bindings must be scalar predicate=none")
        kinds[binding.name] = binding.read.value_kind

    for literal in node.literals:
        if literal.name in kinds:
            raise ValueError(f"duplicate HIR name {literal.name}")
        kinds[literal.name] = _validate_literal(literal)

    for index, expr in enumerate(node.expressions):
        _validate_safe_token(expr.name, f"expression[{index}].name")
        if expr.name in kinds:
            raise ValueError(f"duplicate HIR name {expr.name}")
        if isinstance(expr, ArithHIR):
            _validate_arith(expr, kinds)
            kinds[expr.name] = "u64"
        elif isinstance(expr, CompareHIR):
            _validate_compare(expr, kinds)
            kinds[expr.name] = "bool"
        elif isinstance(expr, BoolExprHIR):
            _validate_bool(expr, kinds)
            kinds[expr.name] = "bool"
        else:
            raise ValueError("unknown HIR v0.8 expression type")

    for role, name in (
        ("condition_name", node.condition_name),
        ("then_name", node.then_name),
        ("else_name", node.else_name),
    ):
        _validate_safe_token(name, role)
        if name not in kinds:
            raise ValueError(f"{role} references unknown name")

    if kinds[node.condition_name] != "bool":
        raise ValueError("parameterized condition must be boolean")
    if kinds[node.then_name] != kinds[node.else_name]:
        raise ValueError("parameterized branch result kinds must match")

    return kinds


def lower_parameterized_program_to_package_ir(
    node: ParameterizedProgramHIR,
    *,
    registry_path: str | Path,
) -> PackageIR:
    kinds = _validate_parameterized_program(node, registry_path)

    child_functions: list[FunctionIR] = []
    constants: list[ConstantIR] = []
    register_by_name: dict[str, int] = {}
    next_constant_id = 1
    next_reg = 0

    def alloc_reg() -> int:
        nonlocal next_reg
        if next_reg >= MAX_VM_REGISTERS:
            raise ValueError("HIR v0.8 VM register budget exceeded")
        reg = next_reg
        next_reg += 1
        return reg

    for parameter in node.parameters:
        register_by_name[parameter.name] = alloc_reg()

    for index, binding in enumerate(node.reads, start=1):
        function, child_constants, next_constant_id = _lower_verified_read_function(
            binding.read,
            registry_path=registry_path,
            function_id=index,
            constant_id_start=next_constant_id,
        )
        child_functions.append(function)
        constants.extend(child_constants)
        register_by_name[binding.name] = alloc_reg()

    instructions: list[IRInstruction] = []

    for binding, function in zip(node.reads, child_functions):
        instructions.append(
            IRInstruction(
                "CALL",
                (register_by_name[binding.name], function.function_id, 0, 0),
            )
        )

    def add_token_constant(value: str) -> int:
        nonlocal next_constant_id
        constant_id = next_constant_id
        next_constant_id += 1
        constants.append(ConstantIR(constant_id, TYPE_UTF8, value))
        return constant_id

    for literal in node.literals:
        reg = alloc_reg()
        register_by_name[literal.name] = reg
        if literal.kind == "u64":
            instructions.append(IRInstruction("U64_CONST", (reg, int(literal.value))))
        else:
            constant_id = add_token_constant(str(literal.value))
            instructions.append(IRInstruction("LOAD_CONST", (reg, constant_id)))

    for expr in node.expressions:
        dst = alloc_reg()
        register_by_name[expr.name] = dst

        if isinstance(expr, ArithHIR):
            lhs = register_by_name[expr.left_name]
            if expr.right_name is not None:
                rhs = register_by_name[expr.right_name]
            else:
                rhs = alloc_reg()
                instructions.append(
                    IRInstruction("U64_CONST", (rhs, int(expr.right_literal)))
                )

            if expr.op == "sub":
                underflow = alloc_reg()
                instructions.append(IRInstruction("I64_LT", (underflow, lhs, rhs)))
                _emit_trap_if_true(
                    instructions,
                    underflow,
                    ARITH_RANGE_TRAP_CODE,
                )
                instructions.append(IRInstruction("I64_SUB", (dst, lhs, rhs)))
            elif expr.op == "div":
                zero = alloc_reg()
                is_zero = alloc_reg()
                instructions.append(IRInstruction("U64_CONST", (zero, 0)))
                instructions.append(IRInstruction("I64_EQ", (is_zero, rhs, zero)))
                _emit_trap_if_true(
                    instructions,
                    is_zero,
                    ARITH_DIV_ZERO_TRAP_CODE,
                )
                instructions.append(IRInstruction("I64_DIV", (dst, lhs, rhs)))
            else:
                instructions.append(
                    IRInstruction(ARITH_OPCODE[expr.op], (dst, lhs, rhs))
                )
                _emit_u64_upper_guard(instructions, dst, alloc_reg)
            continue

        if isinstance(expr, CompareHIR):
            left_reg = register_by_name[expr.left_name]
            left_kind = kinds[expr.left_name]
            if expr.right_name is not None:
                right_reg = register_by_name[expr.right_name]
            else:
                right_reg = alloc_reg()
                if left_kind == "token":
                    constant_id = add_token_constant(str(expr.right_literal))
                    instructions.append(
                        IRInstruction("LOAD_CONST", (right_reg, constant_id))
                    )
                else:
                    instructions.append(
                        IRInstruction("U64_CONST", (right_reg, int(expr.right_literal)))
                    )

            opcode = (
                "TOKEN_EQ"
                if expr.op == "eq" and left_kind == "token"
                else "I64_EQ"
                if expr.op == "eq"
                else "I64_LT"
            )
            instructions.append(
                IRInstruction(opcode, (dst, left_reg, right_reg))
            )
            continue

        input_regs = tuple(register_by_name[name] for name in expr.inputs)
        _emit_bool_logic(instructions, expr.operator, input_regs, dst)

    condition_reg = register_by_name[node.condition_name]
    then_reg = register_by_name[node.then_name]
    else_reg = register_by_name[node.else_name]

    jump_index = len(instructions)
    instructions.append(IRInstruction("JMP_IF", (condition_reg, 0)))
    instructions.append(IRInstruction("RET", (else_reg,)))
    then_target = len(instructions)
    instructions[jump_index] = IRInstruction(
        "JMP_IF",
        (condition_reg, then_target),
    )
    instructions.append(IRInstruction("RET", (then_reg,)))

    main_function = FunctionIR(
        function_id=0,
        arg_count=len(node.parameters),
        register_count=next_reg,
        instructions=tuple(instructions),
    )

    return PackageIR(
        module=ModuleIR(
            entry_function_id=0,
            functions=(main_function, *child_functions),
        ),
        constants=tuple(constants),
    )


def compile_parameterized_program_hir(
    node: ParameterizedProgramHIR,
    *,
    registry_path: str | Path,
) -> bytes:
    return compile_package_ir(
        lower_parameterized_program_to_package_ir(
            node,
            registry_path=registry_path,
        ),
        registry_path=registry_path,
        allow_entry_args=True,
    )
