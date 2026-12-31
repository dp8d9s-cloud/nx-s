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


KNAP2_PATTERN = re.compile(
    r"^knap2_v1_([0-9]{1,4})_w1_([0-9]{1,4})_v2_([0-9]{1,4})_w2_([0-9]{1,4})_cap_([0-9]{1,5})_k_([0-2])$"
)
VALUE_LIMIT = 4095
WEIGHT_LIMIT = 4095
CAPACITY_LIMIT = 8190
ORTOOLS_TIMEOUT_SECONDS = 0.1


@dataclass(frozen=True)
class Knap2Problem:
    v1: int
    w1: int
    v2: int
    w2: int
    capacity: int
    k: int
    token: str


def parse_knap2_problem(problem: object) -> Knap2Problem:
    if not isinstance(problem, str):
        raise SpecialistExecutionError(
            "ortools problem must be token"
        )
    match = KNAP2_PATTERN.fullmatch(problem)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed ortools problem"
        )
    v1, w1, v2, w2, capacity, k = (
        int(match.group(i), 10)
        for i in range(1, 7)
    )
    if v1 > VALUE_LIMIT or v2 > VALUE_LIMIT:
        raise SpecialistExecutionError(
            "ortools value bound exceeded"
        )
    if w1 > WEIGHT_LIMIT or w2 > WEIGHT_LIMIT:
        raise SpecialistExecutionError(
            "ortools weight bound exceeded"
        )
    if capacity > CAPACITY_LIMIT:
        raise SpecialistExecutionError(
            "ortools capacity bound exceeded"
        )
    return Knap2Problem(
        v1=v1,
        w1=w1,
        v2=v2,
        w2=w2,
        capacity=capacity,
        k=k,
        token=problem,
    )


def _load_cp_model() -> Any:
    try:
        return importlib.import_module(
            "ortools.sat.python.cp_model"
        )
    except ModuleNotFoundError as error:
        raise SpecialistExecutionError(
            "ortools runtime unavailable"
        ) from error


def _expected_solution(
    problem: Knap2Problem,
) -> tuple[int, int, int, int] | None:
    candidates: list[
        tuple[int, int, int, int, int]
    ] = []
    for x1 in (0, 1):
        for x2 in (0, 1):
            if x1 + x2 != problem.k:
                continue
            weight = (
                x1 * problem.w1
                + x2 * problem.w2
            )
            if weight > problem.capacity:
                continue
            value = (
                x1 * problem.v1
                + x2 * problem.v2
            )
            tie = x1 * 2 + x2
            candidates.append(
                (value, tie, x1, x2, weight)
            )
    if not candidates:
        return None
    value, _, x1, x2, weight = max(candidates)
    return x1, x2, value, weight


class ORToolsOptimizationProvider:
    specialist_id = "ortools"

    def __init__(self) -> None:
        self.cp_model = _load_cp_model()
        try:
            ortools = importlib.import_module(
                "ortools"
            )
            version = ortools.__version__
        except (ModuleNotFoundError, AttributeError) as error:
            raise SpecialistExecutionError(
                "ortools version unavailable"
            ) from error
        self.source_revision = (
            f"ortools-{version}"
        )
        self.provider_calls = 0
        self.optimizer_calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if operation_id != "solve_knap2_token":
            raise SpecialistExecutionError(
                "ortools provider operation forbidden"
            )
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "ortools provider input_count mismatch"
            )

        self.provider_calls += 1
        problem = parse_knap2_problem(
            inputs[0]
        )
        expected = _expected_solution(problem)

        cp_model = self.cp_model
        model = cp_model.CpModel()
        x1 = model.NewBoolVar("x1")
        x2 = model.NewBoolVar("x2")

        model.Add(
            x1 + x2 == problem.k
        )
        model.Add(
            problem.w1 * x1
            + problem.w2 * x2
            <= problem.capacity
        )
        total_value = (
            problem.v1 * x1
            + problem.v2 * x2
        )
        model.Maximize(
            total_value * 4
            + x1 * 2
            + x2
        )

        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 0
        solver.parameters.max_time_in_seconds = (
            ORTOOLS_TIMEOUT_SECONDS
        )

        self.optimizer_calls += 1
        status = solver.Solve(model)

        if expected is None:
            if status != cp_model.INFEASIBLE:
                raise SpecialistExecutionError(
                    "ortools infeasibility verification failed"
                )
            value = "infeasible"
        else:
            if status not in (
                cp_model.OPTIMAL,
                cp_model.FEASIBLE,
            ):
                raise SpecialistExecutionError(
                    "ortools optimizer did not return a solution"
                )
            solved = (
                int(solver.Value(x1)),
                int(solver.Value(x2)),
                int(solver.Value(total_value)),
                int(
                    solver.Value(x1) * problem.w1
                    + solver.Value(x2) * problem.w2
                ),
            )
            if solved != expected:
                raise SpecialistExecutionError(
                    "ortools optimization verification failed"
                )
            x1_value, x2_value, value_sum, weight_sum = (
                solved
            )
            value = (
                f"opt_x1_{x1_value}_x2_{x2_value}"
                f"_value_{value_sum}_weight_{weight_sum}"
            )

        return ProviderResult(
            value=value,
            provenance=SpecialistProvenance(
                source_id="ortools.local",
                source_revision=self.source_revision,
                record_id=problem.token,
            ),
        )
