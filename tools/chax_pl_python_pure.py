from __future__ import annotations

import re
import sys

from chax_pl_specialist import (
    ProviderResult,
    SpecialistExecutionError,
    SpecialistProvenance,
)


PURE_U64_LIMIT = 1_000_000
SORT4_LIMIT = 999_999
SORT4_PATTERN = re.compile(
    r"^sort4_([0-9]{1,7})_([0-9]{1,7})_([0-9]{1,7})_([0-9]{1,7})$"
)


def _clamp_u64(value: int, low: int, high: int) -> int:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _parse_sort4(problem: object) -> tuple[int, int, int, int]:
    if not isinstance(problem, str):
        raise SpecialistExecutionError(
            "python sort4 problem must be token"
        )
    match = SORT4_PATTERN.fullmatch(problem)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed python sort4 problem"
        )
    values = tuple(
        int(match.group(index), 10)
        for index in range(1, 5)
    )
    if any(value > SORT4_LIMIT for value in values):
        raise SpecialistExecutionError(
            "python sort4 bound exceeded"
        )
    return values


def _sort4_token(problem: str) -> str:
    values = _parse_sort4(problem)
    ordered = sorted(values)
    return "sort4_" + "_".join(
        str(value) for value in ordered
    )


class PythonPureProvider:
    specialist_id = "python"

    def __init__(self) -> None:
        self.source_revision = (
            f"python-{sys.version_info.major}."
            f"{sys.version_info.minor}."
            f"{sys.version_info.micro}"
        )
        self.provider_calls = 0
        self.function_calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        self.provider_calls += 1

        if operation_id == "clamp_u64":
            return self._dispatch_clamp(inputs)
        if operation_id == "sort4_token":
            return self._dispatch_sort4(inputs)
        raise SpecialistExecutionError(
            "python provider operation forbidden"
        )

    def _dispatch_clamp(
        self,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if len(inputs) != 3:
            raise SpecialistExecutionError(
                "python clamp input_count mismatch"
            )
        value, low, high = inputs
        if not all(
            isinstance(item, int) and not isinstance(item, bool)
            for item in inputs
        ):
            raise SpecialistExecutionError(
                "python clamp inputs must be u64"
            )
        if any(item > PURE_U64_LIMIT for item in inputs):
            raise SpecialistExecutionError(
                "python clamp bound exceeded"
            )
        if low > high:
            raise SpecialistExecutionError(
                "python clamp low exceeds high"
            )

        self.function_calls += 1
        result = _clamp_u64(
            int(value),
            int(low),
            int(high),
        )
        if not (
            low <= result <= high
            and result
            == min(max(value, low), high)
        ):
            raise SpecialistExecutionError(
                "python clamp verification failed"
            )

        record_id = (
            f"clamp_v_{value}_lo_{low}_hi_{high}"
        )
        return ProviderResult(
            value=result,
            provenance=SpecialistProvenance(
                source_id="python.pure",
                source_revision=self.source_revision,
                record_id=record_id,
            ),
        )

    def _dispatch_sort4(
        self,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "python sort4 input_count mismatch"
            )
        problem = inputs[0]
        values = _parse_sort4(problem)

        self.function_calls += 1
        result = _sort4_token(problem)
        expected = tuple(sorted(values))
        parsed_result = _parse_sort4(result)
        if parsed_result != expected:
            raise SpecialistExecutionError(
                "python sort4 verification failed"
            )

        return ProviderResult(
            value=result,
            provenance=SpecialistProvenance(
                source_id="python.pure",
                source_revision=self.source_revision,
                record_id=str(problem),
            ),
        )
