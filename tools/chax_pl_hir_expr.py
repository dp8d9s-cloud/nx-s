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
    _validate_u64,
)


MAX_EXPR_READS = 64
MAX_EXPRESSIONS = 128
COMPARE_OPS = frozenset({"eq", "lt"})
BOOL_OPS = frozenset({"all", "any", "not"})


@dataclass(frozen=True)
class CompareHIR:
    name: str
    left_name: str
    op: str
    right_name: str | None = None
    right_literal: object | None = None


@dataclass(frozen=True)
class BoolExprHIR:
    name: str
    operator: str
    inputs: Tuple[str, ...]


ExpressionHIR = CompareHIR | BoolExprHIR


@dataclass(frozen=True)
class NamedExpressionProgramHIR:
    reads: Tuple[NamedReadHIR, ...]
    expressions: Tuple[ExpressionHIR, ...]
    condition_name: str
    then_name: str
    else_name: str


def _validate_compare(expr: CompareHIR, kinds: dict[str, str]) -> None:
    _validate_safe_token(expr.left_name, "left_name")
    if expr.left_name not in kinds:
        raise ValueError("COMPARE left_name references unknown name")
    left_kind = kinds[expr.left_name]
    if left_kind not in {"token", "u64"}:
        raise ValueError("COMPARE left value must be token or u64")
    if expr.op not in COMPARE_OPS:
        raise ValueError("unsupported COMPARE op")
    if expr.op == "lt" and left_kind != "u64":
        raise ValueError("COMPARE lt requires u64")
    if (expr.right_name is None) == (expr.right_literal is None):
        raise ValueError("COMPARE requires exactly one RHS source")

    if expr.right_name is not None:
        _validate_safe_token(expr.right_name, "right_name")
        if expr.right_name not in kinds:
            raise ValueError("COMPARE right_name references unknown name")
        if kinds[expr.right_name] != left_kind:
            raise ValueError("COMPARE named operand kinds must match")
        return

    if left_kind == "token":
        _validate_safe_token(expr.right_literal, "right_literal")
    else:
        _validate_u64(expr.right_literal, "right_literal")


def _validate_bool(expr: BoolExprHIR, kinds: dict[str, str]) -> None:
    if expr.operator not in BOOL_OPS:
        raise ValueError("unsupported BOOL_EXPR operator")
    if expr.operator == "not":
        if len(expr.inputs) != 1:
            raise ValueError("BOOL_EXPR not requires exactly one input")
    elif not 1 <= len(expr.inputs) <= 64:
        raise ValueError("BOOL_EXPR all/any require 1..64 inputs")

    for name in expr.inputs:
        _validate_safe_token(name, "BOOL_EXPR input")
        if name not in kinds:
            raise ValueError("BOOL_EXPR input references unknown name")
        if kinds[name] != "bool":
            raise ValueError("BOOL_EXPR inputs must be boolean")


def _validate_program(
    node: NamedExpressionProgramHIR,
    registry_path: str | Path,
) -> dict[str, str]:
    if not 1 <= len(node.reads) <= MAX_EXPR_READS:
        raise ValueError("HIR named expressions require 1..64 reads")
    if not 1 <= len(node.expressions) <= MAX_EXPRESSIONS:
        raise ValueError("HIR named expressions require 1..128 expressions")

    kinds: dict[str, str] = {}
    for index, binding in enumerate(node.reads):
        _validate_safe_token(binding.name, f"read[{index}].name")
        if binding.name in kinds:
            raise ValueError(f"duplicate HIR name {binding.name}")
        _validate_node(binding.read, registry_path)
        if binding.read.predicate != "none":
            raise ValueError("v0.4 read bindings must be scalar predicate=none")
        kinds[binding.name] = binding.read.value_kind

    for index, expr in enumerate(node.expressions):
        _validate_safe_token(expr.name, f"expression[{index}].name")
        if expr.name in kinds:
            raise ValueError(f"duplicate HIR name {expr.name}")
        if isinstance(expr, CompareHIR):
            _validate_compare(expr, kinds)
        elif isinstance(expr, BoolExprHIR):
            _validate_bool(expr, kinds)
        else:
            raise ValueError("unknown HIR expression type")
        kinds[expr.name] = "bool"

    for role, name in (
        ("condition_name", node.condition_name),
        ("then_name", node.then_name),
        ("else_name", node.else_name),
    ):
        _validate_safe_token(name, role)
        if name not in kinds:
            raise ValueError(f"{role} references unknown name")

    if kinds[node.condition_name] != "bool":
        raise ValueError("named expression condition must be boolean")
    if kinds[node.then_name] != kinds[node.else_name]:
        raise ValueError("named expression branch result kinds must match")
    return kinds


def _emit_bool_logic(
    instructions: list[IRInstruction],
    operator: str,
    input_regs: tuple[int, ...],
    dst: int,
) -> None:
    if operator == "not":
        instructions.append(IRInstruction("U64_CONST", (dst, 0)))
        jump_index = len(instructions)
        instructions.append(IRInstruction("JMP_IF", (input_regs[0], 0)))
        instructions.append(IRInstruction("U64_CONST", (dst, 1)))
        end_target = len(instructions)
        instructions.append(IRInstruction("NOP", ()))
        instructions[jump_index] = IRInstruction(
            "JMP_IF", (input_regs[0], end_target)
        )
        return

    instructions.append(IRInstruction("U64_CONST", (dst, 0)))
    if operator == "all":
        false_jumps: list[int] = []
        for reg in input_regs:
            true_index = len(instructions)
            instructions.append(IRInstruction("JMP_IF", (reg, 0)))
            false_jumps.append(len(instructions))
            instructions.append(IRInstruction("JMP", (0,)))
            continue_target = len(instructions)
            instructions[true_index] = IRInstruction(
                "JMP_IF", (reg, continue_target)
            )
        instructions.append(IRInstruction("U64_CONST", (dst, 1)))
        end_target = len(instructions)
        instructions.append(IRInstruction("NOP", ()))
        for index in false_jumps:
            instructions[index] = IRInstruction("JMP", (end_target,))
        return

    success_jumps: list[tuple[int, int]] = []
    for reg in input_regs:
        index = len(instructions)
        instructions.append(IRInstruction("JMP_IF", (reg, 0)))
        success_jumps.append((index, reg))
    false_jump = len(instructions)
    instructions.append(IRInstruction("JMP", (0,)))
    success_target = len(instructions)
    instructions.append(IRInstruction("U64_CONST", (dst, 1)))
    end_target = len(instructions)
    instructions.append(IRInstruction("NOP", ()))
    for index, reg in success_jumps:
        instructions[index] = IRInstruction("JMP_IF", (reg, success_target))
    instructions[false_jump] = IRInstruction("JMP", (end_target,))


def lower_named_expression_program_to_package_ir(
    node: NamedExpressionProgramHIR,
    *,
    registry_path: str | Path,
) -> PackageIR:
    kinds = _validate_program(node, registry_path)
    child_functions: list[FunctionIR] = []
    constants: list[ConstantIR] = []
    register_by_name: dict[str, int] = {}
    next_constant_id = 1
    next_reg = 0

    for index, binding in enumerate(node.reads, start=1):
        function, child_constants, next_constant_id = _lower_verified_read_function(
            binding.read,
            registry_path=registry_path,
            function_id=index,
            constant_id_start=next_constant_id,
        )
        child_functions.append(function)
        constants.extend(child_constants)
        register_by_name[binding.name] = next_reg
        next_reg += 1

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

    for expr in node.expressions:
        dst = next_reg
        next_reg += 1
        register_by_name[expr.name] = dst

        if isinstance(expr, CompareHIR):
            left_reg = register_by_name[expr.left_name]
            left_kind = kinds[expr.left_name]
            if expr.right_name is not None:
                right_reg = register_by_name[expr.right_name]
            else:
                right_reg = next_reg
                next_reg += 1
                if left_kind == "token":
                    constant_id = add_token_constant(str(expr.right_literal))
                    instructions.append(
                        IRInstruction("LOAD_CONST", (right_reg, constant_id))
                    )
                else:
                    instructions.append(
                        IRInstruction("U64_CONST", (right_reg, int(expr.right_literal)))
                    )

            if expr.op == "eq":
                opcode = "TOKEN_EQ" if left_kind == "token" else "I64_EQ"
            else:
                opcode = "I64_LT"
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
        "JMP_IF", (condition_reg, then_target)
    )
    instructions.append(IRInstruction("RET", (then_reg,)))

    main_function = FunctionIR(
        function_id=0,
        arg_count=0,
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


def compile_named_expression_program_hir(
    node: NamedExpressionProgramHIR,
    *,
    registry_path: str | Path,
) -> bytes:
    return compile_package_ir(
        lower_named_expression_program_to_package_ir(
            node, registry_path=registry_path
        ),
        registry_path=registry_path,
    )
