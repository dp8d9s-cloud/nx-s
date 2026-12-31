from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from typing import Any

from chax_pl_specialist import (
    ProviderResult,
    SpecialistExecutionError,
    SpecialistProvenance,
)


LINEAR_PATTERN = re.compile(
    r"^lin2_a_([0-9]{1,4})_b_([0-9]{1,4})_c_([0-9]{1,4})_x_([0-9]{1,4})$"
)
LINEAR_LIMIT = 4095


@dataclass(frozen=True)
class LinearProblem:
    a: int
    b: int
    c: int
    x_value: int
    token: str


def parse_linear_problem(problem: object) -> LinearProblem:
    if not isinstance(problem, str):
        raise SpecialistExecutionError(
            "sympy problem must be token"
        )
    match = LINEAR_PATTERN.fullmatch(problem)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed sympy problem"
        )
    values = tuple(int(match.group(i), 10) for i in range(1, 5))
    if any(value > LINEAR_LIMIT for value in values):
        raise SpecialistExecutionError(
            "sympy problem bound exceeded"
        )
    return LinearProblem(
        a=values[0],
        b=values[1],
        c=values[2],
        x_value=values[3],
        token=problem,
    )


def _load_sympy() -> Any:
    try:
        return importlib.import_module("sympy")
    except ModuleNotFoundError as error:
        raise SpecialistExecutionError(
            "sympy runtime unavailable"
        ) from error


class SymPyAlgebraProvider:
    specialist_id = "sympy"

    def __init__(self) -> None:
        self.sympy = _load_sympy()
        self.source_revision = f"sympy-{self.sympy.__version__}"
        self.provider_calls = 0
        self.sympy_calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if operation_id != "simplify_eval_linear_token":
            raise SpecialistExecutionError(
                "sympy provider operation forbidden"
            )
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "sympy provider input_count mismatch"
            )

        self.provider_calls += 1
        problem = parse_linear_problem(inputs[0])

        sp = self.sympy
        x = sp.Symbol("x", integer=True, nonnegative=True)
        expression = (
            sp.Integer(problem.a) * x
            + sp.Integer(problem.b) * x
            + sp.Integer(problem.c)
        )

        self.sympy_calls += 1
        simplified = sp.expand(sp.simplify(expression))
        coefficient = int(simplified.coeff(x))
        constant = int(simplified.subs(x, 0))
        evaluated = int(
            simplified.subs(x, problem.x_value)
        )

        expected_coefficient = problem.a + problem.b
        expected_constant = problem.c
        expected_evaluated = (
            expected_coefficient * problem.x_value
            + expected_constant
        )
        if (
            coefficient != expected_coefficient
            or constant != expected_constant
            or evaluated != expected_evaluated
        ):
            raise SpecialistExecutionError(
                "sympy algebra verification failed"
            )

        value = (
            f"lin_c_{coefficient}_k_{constant}_v_{evaluated}"
        )
        return ProviderResult(
            value=value,
            provenance=SpecialistProvenance(
                source_id="sympy.local",
                source_revision=self.source_revision,
                record_id=problem.token,
            ),
        )
