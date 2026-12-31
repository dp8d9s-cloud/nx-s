from __future__ import annotations

import re

from chax_pl_specialist import (
    ProviderResult,
    SpecialistExecutionError,
    SpecialistProvenance,
)


NUMERIC_LIMIT = 1_000_000
RANGE_PATTERN = re.compile(
    r"^range_v_([0-9]{1,7})_lo_([0-9]{1,7})_hi_([0-9]{1,7})$"
)
JUDGE3_PATTERN = re.compile(
    r"^judge3_s1_([0-9]{1,7})_s2_([0-9]{1,7})_s3_([0-9]{1,7})_cap_([0-9]{1,7})$"
)


def _bounded(values: tuple[int, ...], role: str) -> None:
    if any(value > NUMERIC_LIMIT for value in values):
        raise SpecialistExecutionError(
            f"verifier {role} bound exceeded"
        )


def _parse_range(evidence: object) -> tuple[int, int, int]:
    if not isinstance(evidence, str):
        raise SpecialistExecutionError(
            "verifier range evidence must be token"
        )
    match = RANGE_PATTERN.fullmatch(evidence)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed verifier range evidence"
        )
    value, low, high = (
        int(match.group(index), 10)
        for index in range(1, 4)
    )
    _bounded((value, low, high), "range")
    if low > high:
        raise SpecialistExecutionError(
            "verifier range low exceeds high"
        )
    return value, low, high


def _parse_judge3(
    evidence: object,
) -> tuple[int, int, int, int]:
    if not isinstance(evidence, str):
        raise SpecialistExecutionError(
            "verifier judge evidence must be token"
        )
    match = JUDGE3_PATTERN.fullmatch(evidence)
    if match is None:
        raise SpecialistExecutionError(
            "unsupported or malformed verifier judge evidence"
        )
    s1, s2, s3, cap = (
        int(match.group(index), 10)
        for index in range(1, 5)
    )
    _bounded((s1, s2, s3, cap), "judge")
    return s1, s2, s3, cap


def _assert_range(evidence: str) -> str:
    value, low, high = _parse_range(evidence)
    return "pass" if low <= value <= high else "fail"


def _judge_min3(evidence: str) -> str:
    s1, s2, s3, cap = _parse_judge3(evidence)
    eligible = [
        (score, index)
        for index, score in enumerate(
            (s1, s2, s3),
            start=1,
        )
        if score <= cap
    ]
    if not eligible:
        return "reject"
    _, winner = min(eligible)
    return f"winner_{winner}"


class VerifierJudgeProvider:
    specialist_id = "verifier"

    def __init__(self) -> None:
        self.source_revision = "verifier-v2.0"
        self.provider_calls = 0
        self.judge_calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        self.provider_calls += 1
        if operation_id == "assert_range_token":
            return self._dispatch_range(inputs)
        if operation_id == "judge_min3_token":
            return self._dispatch_judge(inputs)
        raise SpecialistExecutionError(
            "verifier provider operation forbidden"
        )

    def _dispatch_range(
        self,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "verifier range input_count mismatch"
            )
        evidence = inputs[0]
        _parse_range(evidence)
        self.judge_calls += 1
        result = _assert_range(str(evidence))
        if result not in {"pass", "fail"}:
            raise SpecialistExecutionError(
                "verifier range result invalid"
            )
        return ProviderResult(
            value=result,
            provenance=SpecialistProvenance(
                source_id="verifier.local",
                source_revision=self.source_revision,
                record_id=str(evidence),
            ),
        )

    def _dispatch_judge(
        self,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if len(inputs) != 1:
            raise SpecialistExecutionError(
                "verifier judge input_count mismatch"
            )
        evidence = inputs[0]
        scores = _parse_judge3(evidence)
        self.judge_calls += 1
        result = _judge_min3(str(evidence))

        s1, s2, s3, cap = scores
        eligible = [
            (score, index)
            for index, score in enumerate(
                (s1, s2, s3),
                start=1,
            )
            if score <= cap
        ]
        expected = (
            "reject"
            if not eligible
            else f"winner_{min(eligible)[1]}"
        )
        if result != expected:
            raise SpecialistExecutionError(
                "verifier judge result verification failed"
            )

        return ProviderResult(
            value=result,
            provenance=SpecialistProvenance(
                source_id="verifier.local",
                source_revision=self.source_revision,
                record_id=str(evidence),
            ),
        )
