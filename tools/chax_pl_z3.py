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


SUM2_PATTERN = re.compile(
    r"^sum2_t_([0-9]{1,5})_m_([0-9]{1,5})$"
)
SUM2_LIMIT = 65535
Z3_TIMEOUT_MS = 100


@dataclass(frozen=True)
class Sum2Problem:
    target: int
    max_value: int
    token: str


def parse_sum2_problem(problem: object) -> Sum2Problem:
    if not isinstance(problem, str):
        raise SpecialistExecutionError(
            "z3 problem must be token"
        )
    match = SUM2_PATTERN.fullmatch(problem)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed z3 problem"
        )
    target = int(match.group(1), 10)
    max_value = int(match.group(2), 10)
    if target > SUM2_LIMIT or max_value > SUM2_LIMIT:
        raise SpecialistExecutionError(
            "z3 problem bound exceeded"
        )
    return Sum2Problem(
        target=target,
        max_value=max_value,
        token=problem,
    )


def _load_z3() -> Any:
    try:
        return importlib.import_module("z3")
    except ModuleNotFoundError as error:
        raise SpecialistExecutionError(
            "z3-solver runtime unavailable"
        ) from error


class Z3SolverProvider:
    specialist_id = "z3"

    def __init__(self) -> None:
        self.z3 = _load_z3()
        version = self.z3.get_version_string()
        self.source_revision = f"z3-{version}"
        self.provider_calls = 0
        self.solver_calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if operation_id != "solve_sum2_token":
            raise SpecialistExecutionError(
                "z3 provider operation forbidden"
            )
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "z3 provider input_count mismatch"
            )

        self.provider_calls += 1
        problem = parse_sum2_problem(inputs[0])

        z3 = self.z3
        x = z3.Int("x")
        y = z3.Int("y")
        solver = z3.Optimize()
        solver.set(timeout=Z3_TIMEOUT_MS)
        solver.add(x >= 0)
        solver.add(y >= 0)
        solver.add(x <= problem.max_value)
        solver.add(y <= problem.max_value)
        solver.add(x + y == problem.target)
        solver.minimize(x)
        solver.minimize(y)

        self.solver_calls += 1
        status = solver.check()

        if status == z3.unsat:
            value = "unsat"
        elif status == z3.sat:
            model = solver.model()
            x_value = model.eval(
                x,
                model_completion=True,
            ).as_long()
            y_value = model.eval(
                y,
                model_completion=True,
            ).as_long()
            if (
                x_value < 0
                or y_value < 0
                or x_value > problem.max_value
                or y_value > problem.max_value
                or x_value + y_value != problem.target
            ):
                raise SpecialistExecutionError(
                    "z3 model verification failed"
                )
            value = (
                f"sat_x_{x_value}_y_{y_value}"
            )
        else:
            raise SpecialistExecutionError(
                "z3 solver returned unknown"
            )

        return ProviderResult(
            value=value,
            provenance=SpecialistProvenance(
                source_id="z3.local",
                source_revision=self.source_revision,
                record_id=problem.token,
            ),
        )
