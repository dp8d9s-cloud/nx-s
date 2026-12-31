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
    U64_MAX,
    _lower_verified_read_function,
    _validate_node,
    _validate_safe_token,
    _validate_u64,
)
from chax_pl_hir_expr import (
    BoolExprHIR,
    CompareHIR,
    _emit_bool_logic,
    _validate_bool,
    _validate_compare,
)


ARITH_OPS = frozenset({"add", "sub", "mul", "div"})
ARITH_OPCODE = {
    "add": "I64_ADD",
    "sub": "I64_SUB",
    "mul": "I64_MUL",
    "div": "I64_DIV",
}
ARITH_RANGE_TRAP_CODE = 0xA501
ARITH_DIV_ZERO_TRAP_CODE = 0xA502
MAX_V05_READS = 64
MAX_V05_LITERALS = 64
MAX_V05_EXPRESSIONS = 128
MAX_VM_REGISTERS = 255


@dataclass(frozen=True)
class NamedLiteralHIR:
    name: str
    kind: str
    value: object


@dataclass(frozen=True)
class ArithHIR:
    name: str
    op: str
    left_name: str
    right_name: str | None = None
    right_literal: object | None = None


V05ExpressionHIR = ArithHIR | CompareHIR | BoolExprHIR


@dataclass(frozen=True)
class NamedArithmeticProgramHIR:
    reads: Tuple[NamedReadHIR, ...]
    literals: Tuple[NamedLiteralHIR, ...]
    expressions: Tuple[V05ExpressionHIR, ...]
    condition_name: str
    then_name: str
    else_name: str


def _validate_literal(literal: NamedLiteralHIR) -> str:
    _validate_safe_token(literal.name, "literal.name")
    if literal.kind == "u64":
        _validate_u64(literal.value, "literal.value")
        return "u64"
    if literal.kind == "token":
        _validate_safe_token(literal.value, "literal.value")
        return "token"
    raise ValueError("unsupported NAMED_LITERAL kind")


def _validate_arith(expr: ArithHIR, kinds: dict[str, str]) -> None:
    _validate_safe_token(expr.left_name, "ARITH left_name")
    if expr.left_name not in kinds:
        raise ValueError("ARITH left_name references unknown name")
    if kinds[expr.left_name] != "u64":
        raise ValueError("ARITH left operand must be u64")
    if expr.op not in ARITH_OPS:
        raise ValueError("unsupported ARITH op")
    if (expr.right_name is None) == (expr.right_literal is None):
        raise ValueError("ARITH requires exactly one RHS source")

    if expr.right_name is not None:
        _validate_safe_token(expr.right_name, "ARITH right_name")
        if expr.right_name not in kinds:
            raise ValueError("ARITH right_name references unknown name")
        if kinds[expr.right_name] != "u64":
            raise ValueError("ARITH right operand must be u64")
        return

    _validate_u64(expr.right_literal, "ARITH right_literal")
    if expr.op == "div" and int(expr.right_literal) == 0:
        raise ValueError("ARITH divide-by-zero literal")


def _validate_program(
    node: NamedArithmeticProgramHIR,
    registry_path: str | Path,
) -> dict[str, str]:
    if not 0 <= len(node.reads) <= MAX_V05_READS:
        raise ValueError("HIR v0.5 allows 0..64 reads")
    if not 0 <= len(node.literals) <= MAX_V05_LITERALS:
        raise ValueError("HIR v0.5 allows 0..64 literals")
    if not 1 <= len(node.expressions) <= MAX_V05_EXPRESSIONS:
        raise ValueError("HIR v0.5 requires 1..128 expressions")

    kinds: dict[str, str] = {}
    for index, binding in enumerate(node.reads):
        _validate_safe_token(binding.name, f"read[{index}].name")
        if binding.name in kinds:
            raise ValueError(f"duplicate HIR name {binding.name}")
        _validate_node(binding.read, registry_path)
        if binding.read.predicate != "none":
            raise ValueError("v0.5 read bindings must be scalar predicate=none")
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
            raise ValueError("unknown HIR v0.5 expression type")

    for role, name in (
        ("condition_name", node.condition_name),
        ("then_name", node.then_name),
        ("else_name", node.else_name),
    ):
        _validate_safe_token(name, role)
        if name not in kinds:
            raise ValueError(f"{role} references unknown name")

    if kinds[node.condition_name] != "bool":
        raise ValueError("named arithmetic condition must be boolean")
    if kinds[node.then_name] != kinds[node.else_name]:
        raise ValueError("named arithmetic branch result kinds must match")
    return kinds


def _emit_trap_if_true(
    instructions: list[IRInstruction],
    condition_reg: int,
    trap_code: int,
) -> None:
    trap_jump = len(instructions)
    instructions.append(IRInstruction("JMP_IF", (condition_reg, 0)))
    success_jump = len(instructions)
    instructions.append(IRInstruction("JMP", (0,)))
    trap_target = len(instructions)
    instructions.append(IRInstruction("TRAP", (trap_code,)))
    success_target = len(instructions)
    instructions[trap_jump] = IRInstruction(
        "JMP_IF", (condition_reg, trap_target)
    )
    instructions[success_jump] = IRInstruction("JMP", (success_target,))


def _emit_u64_upper_guard(
    instructions: list[IRInstruction],
    value_reg: int,
    alloc_reg,
) -> None:
    max_reg = alloc_reg()
    lt_reg = alloc_reg()
    eq_reg = alloc_reg()
    instructions.append(IRInstruction("U64_CONST", (max_reg, U64_MAX)))
    instructions.append(IRInstruction("I64_LT", (lt_reg, value_reg, max_reg)))
    instructions.append(IRInstruction("I64_EQ", (eq_reg, value_reg, max_reg)))
    lt_jump = len(instructions)
    instructions.append(IRInstruction("JMP_IF", (lt_reg, 0)))
    eq_jump = len(instructions)
    instructions.append(IRInstruction("JMP_IF", (eq_reg, 0)))
    instructions.append(IRInstruction("TRAP", (ARITH_RANGE_TRAP_CODE,)))
    success_target = len(instructions)
    instructions[lt_jump] = IRInstruction("JMP_IF", (lt_reg, success_target))
    instructions[eq_jump] = IRInstruction("JMP_IF", (eq_reg, success_target))


def lower_named_arithmetic_program_to_package_ir(
    node: NamedArithmeticProgramHIR,
    *,
    registry_path: str | Path,
) -> PackageIR:
    kinds = _validate_program(node, registry_path)
    child_functions: list[FunctionIR] = []
    constants: list[ConstantIR] = []
    register_by_name: dict[str, int] = {}
    next_constant_id = 1
    next_reg = 0

    def alloc_reg() -> int:
        nonlocal next_reg
        if next_reg >= MAX_VM_REGISTERS:
            raise ValueError("HIR v0.5 VM register budget exceeded")
        reg = next_reg
        next_reg += 1
        return reg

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
                    instructions, underflow, ARITH_RANGE_TRAP_CODE
                )
                instructions.append(IRInstruction("I64_SUB", (dst, lhs, rhs)))
            elif expr.op == "div":
                zero = alloc_reg()
                is_zero = alloc_reg()
                instructions.append(IRInstruction("U64_CONST", (zero, 0)))
                instructions.append(IRInstruction("I64_EQ", (is_zero, rhs, zero)))
                _emit_trap_if_true(
                    instructions, is_zero, ARITH_DIV_ZERO_TRAP_CODE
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
                "TOKEN_EQ" if expr.op == "eq" and left_kind == "token"
                else "I64_EQ" if expr.op == "eq"
                else "I64_LT"
            )
            instructions.append(IRInstruction(opcode, (dst, left_reg, right_reg)))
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


def compile_named_arithmetic_program_hir(
    node: NamedArithmeticProgramHIR,
    *,
    registry_path: str | Path,
) -> bytes:
    return compile_package_ir(
        lower_named_arithmetic_program_to_package_ir(
            node, registry_path=registry_path
        ),
        registry_path=registry_path,
    )
