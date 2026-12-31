from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from chax_pl_hir import U64_MAX
from chax_pl_hir_arith import (
    ArithHIR,
    NamedArithmeticProgramHIR,
    NamedLiteralHIR,
    _validate_program,
    compile_named_arithmetic_program_hir,
)
from chax_pl_hir_expr import BoolExprHIR, CompareHIR


@dataclass(frozen=True)
class OptimizationReport:
    constant_folds: int = 0
    cse_eliminations: int = 0
    dead_expressions: int = 0
    dead_literals: int = 0
    alias_rewrites: int = 0


@dataclass(frozen=True)
class OptimizationResult:
    program: NamedArithmeticProgramHIR
    report: OptimizationReport


def _resolve(aliases: dict[str, str], name: str) -> str:
    current = name
    seen: set[str] = set()
    while current in aliases and aliases[current] != current:
        if current in seen:
            raise ValueError("optimizer alias cycle")
        seen.add(current)
        current = aliases[current]
    return current


def _arith_constant_value(op: str, lhs: int, rhs: int) -> int | None:
    if op == "add":
        value = lhs + rhs
        return value if value <= U64_MAX else None
    if op == "sub":
        return lhs - rhs if lhs >= rhs else None
    if op == "mul":
        value = lhs * rhs
        return value if value <= U64_MAX else None
    if op == "div":
        return lhs // rhs if rhs != 0 else None
    raise ValueError("unknown arithmetic op")


def _expr_dependencies(expr) -> tuple[str, ...]:
    if isinstance(expr, ArithHIR):
        deps = [expr.left_name]
        if expr.right_name is not None:
            deps.append(expr.right_name)
        return tuple(deps)
    if isinstance(expr, CompareHIR):
        deps = [expr.left_name]
        if expr.right_name is not None:
            deps.append(expr.right_name)
        return tuple(deps)
    if isinstance(expr, BoolExprHIR):
        return tuple(expr.inputs)
    raise ValueError("unknown optimizer expression")
def _rewrite_expr(expr, aliases: dict[str, str]):
    if isinstance(expr, ArithHIR):
        return replace(
            expr,
            left_name=_resolve(aliases, expr.left_name),
            right_name=(
                _resolve(aliases, expr.right_name)
                if expr.right_name is not None
                else None
            ),
        )
    if isinstance(expr, CompareHIR):
        return replace(
            expr,
            left_name=_resolve(aliases, expr.left_name),
            right_name=(
                _resolve(aliases, expr.right_name)
                if expr.right_name is not None
                else None
            ),
        )
    if isinstance(expr, BoolExprHIR):
        return replace(
            expr,
            inputs=tuple(_resolve(aliases, name) for name in expr.inputs),
        )
    raise ValueError("unknown optimizer expression")


def _cse_key(expr):
    if isinstance(expr, ArithHIR):
        rhs = ("name", expr.right_name) if expr.right_name is not None else ("literal", expr.right_literal)
        return ("arith", expr.op, expr.left_name, rhs)
    if isinstance(expr, CompareHIR):
        rhs = ("name", expr.right_name) if expr.right_name is not None else ("literal", expr.right_literal)
        return ("compare", expr.op, expr.left_name, rhs)
    if isinstance(expr, BoolExprHIR):
        return ("bool", expr.operator, tuple(expr.inputs))
    raise ValueError("unknown optimizer expression")


def optimize_named_arithmetic_program(
    node: NamedArithmeticProgramHIR,
    *,
    registry_path: str | Path,
) -> OptimizationResult:
    _validate_program(node, registry_path)

    aliases: dict[str, str] = {}
    known: dict[str, tuple[str, object]] = {}
    for read in node.reads:
        aliases[read.name] = read.name
    for literal in node.literals:
        aliases[literal.name] = literal.name
        known[literal.name] = (literal.kind, literal.value)

    literals = list(node.literals)
    expressions = []
    seen: dict[tuple, str] = {}
    constant_folds = 0
    cse_eliminations = 0

    for original in node.expressions:
        expr = _rewrite_expr(original, aliases)

        if isinstance(expr, ArithHIR):
            left_known = known.get(expr.left_name)
            if expr.right_name is not None:
                right_known = known.get(expr.right_name)
            else:
                right_known = ("u64", expr.right_literal)

            if (
                left_known is not None
                and right_known is not None
                and left_known[0] == "u64"
                and right_known[0] == "u64"
            ):
                folded = _arith_constant_value(
                    expr.op, int(left_known[1]), int(right_known[1])
                )
                if folded is not None:
                    literals.append(NamedLiteralHIR(expr.name, "u64", folded))
                    known[expr.name] = ("u64", folded)
                    aliases[expr.name] = expr.name
                    constant_folds += 1
                    continue

        key = _cse_key(expr)
        prior = seen.get(key)
        if prior is not None:
            aliases[expr.name] = prior
            cse_eliminations += 1
            continue

        seen[key] = expr.name
        aliases[expr.name] = expr.name
        expressions.append(expr)
    condition_name = _resolve(aliases, node.condition_name)
    then_name = _resolve(aliases, node.then_name)
    else_name = _resolve(aliases, node.else_name)

    needed = {condition_name, then_name, else_name}
    for expr in expressions:
        if isinstance(expr, ArithHIR):
            needed.add(expr.name)

    kept_reversed = []
    dead_expressions = 0
    for expr in reversed(expressions):
        if expr.name in needed:
            kept_reversed.append(expr)
            needed.update(_expr_dependencies(expr))
        else:
            dead_expressions += 1
    kept_expressions = tuple(reversed(kept_reversed))

    kept_literals = []
    dead_literals = 0
    for literal in literals:
        if literal.name in needed:
            kept_literals.append(literal)
        else:
            dead_literals += 1

    optimized = NamedArithmeticProgramHIR(
        reads=node.reads,
        literals=tuple(kept_literals),
        expressions=kept_expressions,
        condition_name=condition_name,
        then_name=then_name,
        else_name=else_name,
    )
    _validate_program(optimized, registry_path)

    alias_rewrites = sum(
        1 for name, target in aliases.items() if name != target
    )
    return OptimizationResult(
        program=optimized,
        report=OptimizationReport(
            constant_folds=constant_folds,
            cse_eliminations=cse_eliminations,
            dead_expressions=dead_expressions,
            dead_literals=dead_literals,
            alias_rewrites=alias_rewrites,
        ),
    )


def compile_optimized_named_arithmetic_program_hir(
    node: NamedArithmeticProgramHIR,
    *,
    registry_path: str | Path,
) -> tuple[bytes, OptimizationReport]:
    result = optimize_named_arithmetic_program(
        node, registry_path=registry_path
    )
    payload = compile_named_arithmetic_program_hir(
        result.program, registry_path=registry_path
    )
    return payload, result.report
