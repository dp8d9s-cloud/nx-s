from __future__ import annotations

import re

from chax_pl_specialist import (
    ProviderResult,
    SpecialistExecutionError,
    SpecialistProvenance,
)


ROUTE_PATTERN = re.compile(
    r"^qroute_b_([0-9]{1,3})_q_([0-9]{1,3})_d_([0-9]{1,5})_avail_([0-9]{1,6})_need_([0-9]{1,6})$"
)

BENEFIT_MAX = 100
QUBIT_MIN = 1
QUBIT_MAX = 127
DEPTH_MAX = 10_000
BUDGET_MS_MAX = 600_000
NEED_MS_MAX = 600_000

QUANTUM_BENEFIT_THRESHOLD = 60
QUANTUM_QUBIT_MIN = 2
QUANTUM_QUBIT_MAX = 20
QUANTUM_DEPTH_MAX = 200


def _parse_route(
    evidence: object,
) -> tuple[int, int, int, int, int]:
    if not isinstance(evidence, str):
        raise SpecialistExecutionError(
            "quantum route evidence must be token"
        )
    match = ROUTE_PATTERN.fullmatch(evidence)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed quantum route evidence"
        )
    benefit, qubits, depth, available_ms, need_ms = (
        int(match.group(index), 10)
        for index in range(1, 6)
    )
    if benefit > BENEFIT_MAX:
        raise SpecialistExecutionError(
            "quantum route benefit bound exceeded"
        )
    if not QUBIT_MIN <= qubits <= QUBIT_MAX:
        raise SpecialistExecutionError(
            "quantum route qubit bound exceeded"
        )
    if depth > DEPTH_MAX:
        raise SpecialistExecutionError(
            "quantum route depth bound exceeded"
        )
    if available_ms > BUDGET_MS_MAX:
        raise SpecialistExecutionError(
            "quantum route budget bound exceeded"
        )
    if need_ms > NEED_MS_MAX:
        raise SpecialistExecutionError(
            "quantum route need bound exceeded"
        )
    return benefit, qubits, depth, available_ms, need_ms


def _route(
    evidence: str,
) -> str:
    benefit, qubits, depth, available_ms, need_ms = (
        _parse_route(evidence)
    )
    if (
        benefit < QUANTUM_BENEFIT_THRESHOLD
        or qubits < QUANTUM_QUBIT_MIN
    ):
        return "classical"
    if (
        qubits <= QUANTUM_QUBIT_MAX
        and depth <= QUANTUM_DEPTH_MAX
        and need_ms <= available_ms
    ):
        return "quantum_candidate"
    return "fallback"


class QuantumRouterProvider:
    specialist_id = "quantum_router"

    def __init__(self) -> None:
        self.source_revision = "qrouter-v2.1"
        self.provider_calls = 0
        self.route_calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        self.provider_calls += 1
        if operation_id != "route_workload_token":
            raise SpecialistExecutionError(
                "quantum router operation forbidden"
            )
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "quantum router input_count mismatch"
            )
        evidence = inputs[0]
        _parse_route(evidence)

        self.route_calls += 1
        result = _route(str(evidence))
        if result not in {
            "classical",
            "quantum_candidate",
            "fallback",
        }:
            raise SpecialistExecutionError(
                "quantum router result invalid"
            )

        return ProviderResult(
            value=result,
            provenance=SpecialistProvenance(
                source_id="quantum.router",
                source_revision=self.source_revision,
                record_id=str(evidence),
            ),
        )
