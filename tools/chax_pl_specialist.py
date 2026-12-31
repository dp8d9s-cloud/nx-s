from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
import json
from pathlib import Path
from typing import Callable, Mapping, Protocol, Sequence

from chax_pl_capabilities import SAFE_TOKEN
from chax_pl_invocation import (
    InvocationArgSpec,
    InvocationSchema,
    SUPPORTED_INVOCATION_TYPES,
    normalize_invocation_args,
)


REGISTRY_SCHEMA_VERSION = "chax.specialist_registry.v1"
SPECIALIST_REQUEST_VERSION = "chax.specialist_request.v1"
SPECIALIST_RESULT_VERSION = "chax.specialist_result.v1"
REQUEST_DOMAIN = b"CHAX-SPECIALIST-REQUEST-v1\x00"
RESULT_DOMAIN = b"CHAX-SPECIALIST-RESULT-v1\x00"


class SpecialistValidationError(ValueError):
    pass


class SpecialistExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class SpecialistOperation:
    specialist_id: str
    operation_id: str
    authority: str
    inputs: tuple[InvocationArgSpec, ...]
    result_kind: str


@dataclass(frozen=True)
class SpecialistRegistry:
    operations: tuple[SpecialistOperation, ...]

    @cached_property
    def by_key(self) -> dict[tuple[str, str], SpecialistOperation]:
        return {
            (item.specialist_id, item.operation_id): item
            for item in self.operations
        }


@dataclass(frozen=True)
class SpecialistRequest:
    request_id: str
    correlation_request_id: str
    node_id: str
    specialist_id: str
    operation_id: str
    inputs: tuple[object, ...]


@dataclass(frozen=True)
class SpecialistProvenance:
    source_id: str
    source_revision: str
    record_id: str


@dataclass(frozen=True)
class ProviderResult:
    value: object
    provenance: SpecialistProvenance


@dataclass(frozen=True)
class SpecialistResult:
    result_id: str
    specialist_request_id: str
    specialist_id: str
    operation_id: str
    result_kind: str
    result_value: object
    provenance: SpecialistProvenance
    verifier_status: str = "verified"


class SpecialistProvider(Protocol):
    specialist_id: str

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        ...


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _safe_token(value: object, role: str) -> str:
    if (
        not isinstance(value, str)
        or SAFE_TOKEN.fullmatch(value) is None
    ):
        raise SpecialistValidationError(
            f"{role} must be SAFE_TOKEN"
        )
    return value


def _load_json(path: str | Path) -> dict:
    parsed = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise SpecialistValidationError(
            "specialist registry root must be object"
        )
    return parsed


def load_specialist_registry(
    path: str | Path,
) -> SpecialistRegistry:
    doc = _load_json(path)
    if doc.get("schema_version") != REGISTRY_SCHEMA_VERSION:
        raise SpecialistValidationError(
            "unsupported specialist registry schema"
        )
    raw_specialists = doc.get("specialists")
    if not isinstance(raw_specialists, list):
        raise SpecialistValidationError(
            "specialists must be a list"
        )

    operations: list[SpecialistOperation] = []
    seen_specialists: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()

    for raw_specialist in raw_specialists:
        if not isinstance(raw_specialist, dict):
            raise SpecialistValidationError(
                "specialist entry must be object"
            )
        specialist_id = _safe_token(
            raw_specialist.get("id"),
            "specialist_id",
        )
        if specialist_id in seen_specialists:
            raise SpecialistValidationError(
                f"duplicate specialist_id {specialist_id}"
            )
        seen_specialists.add(specialist_id)

        authority = raw_specialist.get("authority")
        if authority not in {"read_only", "pure"}:
            raise SpecialistValidationError(
                f"specialist {specialist_id}: unsupported authority"
            )

        raw_operations = raw_specialist.get("operations")
        if not isinstance(raw_operations, list) or not raw_operations:
            raise SpecialistValidationError(
                f"specialist {specialist_id}: operations required"
            )

        for raw_operation in raw_operations:
            if not isinstance(raw_operation, dict):
                raise SpecialistValidationError(
                    "operation entry must be object"
                )
            operation_id = _safe_token(
                raw_operation.get("id"),
                "operation_id",
            )
            key = (specialist_id, operation_id)
            if key in seen_keys:
                raise SpecialistValidationError(
                    f"duplicate specialist operation {specialist_id}.{operation_id}"
                )
            seen_keys.add(key)

            raw_inputs = raw_operation.get("inputs")
            if not isinstance(raw_inputs, list):
                raise SpecialistValidationError(
                    f"{specialist_id}.{operation_id}: inputs must be list"
                )
            specs: list[InvocationArgSpec] = []
            names: set[str] = set()
            for index, raw_input in enumerate(raw_inputs):
                if not isinstance(raw_input, dict):
                    raise SpecialistValidationError(
                        f"{specialist_id}.{operation_id}: input[{index}] invalid"
                    )
                name = _safe_token(
                    raw_input.get("name"),
                    f"{specialist_id}.{operation_id} input name",
                )
                if name in names:
                    raise SpecialistValidationError(
                        f"{specialist_id}.{operation_id}: duplicate input {name}"
                    )
                names.add(name)
                kind = raw_input.get("kind")
                if kind not in SUPPORTED_INVOCATION_TYPES:
                    raise SpecialistValidationError(
                        f"{specialist_id}.{operation_id}: unsupported input type"
                    )
                specs.append(
                    InvocationArgSpec(name=name, kind=kind)
                )

            result_kind = raw_operation.get("result_kind")
            if result_kind not in SUPPORTED_INVOCATION_TYPES:
                raise SpecialistValidationError(
                    f"{specialist_id}.{operation_id}: unsupported result type"
                )
            operations.append(
                SpecialistOperation(
                    specialist_id=specialist_id,
                    operation_id=operation_id,
                    authority=authority,
                    inputs=tuple(specs),
                    result_kind=result_kind,
                )
            )

    return SpecialistRegistry(
        operations=tuple(
            sorted(
                operations,
                key=lambda item: (
                    item.specialist_id,
                    item.operation_id,
                ),
            )
        )
    )


def operation_for(
    registry: SpecialistRegistry,
    specialist_id: str,
    operation_id: str,
) -> SpecialistOperation:
    _safe_token(specialist_id, "specialist_id")
    _safe_token(operation_id, "operation_id")
    operation = registry.by_key.get(
        (specialist_id, operation_id)
    )
    if operation is None:
        raise SpecialistValidationError(
            f"unknown specialist operation {specialist_id}.{operation_id}"
        )
    return operation


def _typed_value_json(kind: str, value: object) -> object:
    if kind == "u64":
        return str(value)
    return value


def _request_payload(
    *,
    correlation_request_id: str,
    node_id: str,
    operation: SpecialistOperation,
    inputs: tuple[object, ...],
) -> dict[str, object]:
    return {
        "version": SPECIALIST_REQUEST_VERSION,
        "correlation_request_id": correlation_request_id,
        "node_id": node_id,
        "specialist_id": operation.specialist_id,
        "operation_id": operation.operation_id,
        "inputs": [
            {
                "name": spec.name,
                "kind": spec.kind,
                "value": _typed_value_json(
                    spec.kind,
                    value,
                ),
            }
            for spec, value in zip(operation.inputs, inputs)
        ],
    }


def build_specialist_request(
    registry: SpecialistRegistry,
    *,
    correlation_request_id: str,
    node_id: str,
    specialist_id: str,
    operation_id: str,
    inputs: Sequence[object],
) -> SpecialistRequest:
    correlation_request_id = _safe_token(
        correlation_request_id,
        "correlation_request_id",
    )
    node_id = _safe_token(node_id, "node_id")
    operation = operation_for(
        registry,
        specialist_id,
        operation_id,
    )
    schema = InvocationSchema(operation.inputs)
    try:
        normalized = normalize_invocation_args(
            schema,
            inputs,
        )
    except ValueError as error:
        raise SpecialistValidationError(
            str(error)
        ) from error

    payload = _request_payload(
        correlation_request_id=correlation_request_id,
        node_id=node_id,
        operation=operation,
        inputs=normalized,
    )
    digest = sha256()
    digest.update(REQUEST_DOMAIN)
    digest.update(_canonical_json_bytes(payload))
    return SpecialistRequest(
        request_id=digest.hexdigest(),
        correlation_request_id=correlation_request_id,
        node_id=node_id,
        specialist_id=operation.specialist_id,
        operation_id=operation.operation_id,
        inputs=normalized,
    )


def canonical_specialist_request_bytes(
    request: SpecialistRequest,
    registry: SpecialistRegistry,
) -> bytes:
    rebuilt = build_specialist_request(
        registry,
        correlation_request_id=request.correlation_request_id,
        node_id=request.node_id,
        specialist_id=request.specialist_id,
        operation_id=request.operation_id,
        inputs=request.inputs,
    )
    if rebuilt.request_id != request.request_id:
        raise SpecialistValidationError(
            "specialist request_id mismatch"
        )
    operation = operation_for(
        registry,
        request.specialist_id,
        request.operation_id,
    )
    return _canonical_json_bytes(
        {
            "request_id": request.request_id,
            **_request_payload(
                correlation_request_id=request.correlation_request_id,
                node_id=request.node_id,
                operation=operation,
                inputs=request.inputs,
            ),
        }
    )


def _validate_typed_result(
    kind: str,
    value: object,
) -> object:
    schema = InvocationSchema(
        (InvocationArgSpec(name="result", kind=kind),)
    )
    try:
        return normalize_invocation_args(
            schema,
            (value,),
        )[0]
    except ValueError as error:
        raise SpecialistValidationError(
            f"specialist result invalid: {error}"
        ) from error


def _validate_provenance(
    provenance: SpecialistProvenance,
) -> SpecialistProvenance:
    return SpecialistProvenance(
        source_id=_safe_token(
            provenance.source_id,
            "provenance source_id",
        ),
        source_revision=_safe_token(
            provenance.source_revision,
            "provenance source_revision",
        ),
        record_id=_safe_token(
            provenance.record_id,
            "provenance record_id",
        ),
    )


def _result_payload(
    *,
    request: SpecialistRequest,
    operation: SpecialistOperation,
    value: object,
    provenance: SpecialistProvenance,
) -> dict[str, object]:
    return {
        "version": SPECIALIST_RESULT_VERSION,
        "specialist_request_id": request.request_id,
        "specialist_id": operation.specialist_id,
        "operation_id": operation.operation_id,
        "result_kind": operation.result_kind,
        "result_value": _typed_value_json(
            operation.result_kind,
            value,
        ),
        "provenance": {
            "source_id": provenance.source_id,
            "source_revision": provenance.source_revision,
            "record_id": provenance.record_id,
        },
        "verifier_status": "verified",
    }


def build_specialist_result(
    registry: SpecialistRegistry,
    *,
    request: SpecialistRequest,
    value: object,
    provenance: SpecialistProvenance,
) -> SpecialistResult:
    canonical_specialist_request_bytes(
        request,
        registry,
    )
    operation = operation_for(
        registry,
        request.specialist_id,
        request.operation_id,
    )
    normalized_value = _validate_typed_result(
        operation.result_kind,
        value,
    )
    provenance = _validate_provenance(provenance)
    payload = _result_payload(
        request=request,
        operation=operation,
        value=normalized_value,
        provenance=provenance,
    )
    digest = sha256()
    digest.update(RESULT_DOMAIN)
    digest.update(_canonical_json_bytes(payload))
    return SpecialistResult(
        result_id=digest.hexdigest(),
        specialist_request_id=request.request_id,
        specialist_id=operation.specialist_id,
        operation_id=operation.operation_id,
        result_kind=operation.result_kind,
        result_value=normalized_value,
        provenance=provenance,
        verifier_status="verified",
    )


def canonical_specialist_result_bytes(
    result: SpecialistResult,
    request: SpecialistRequest,
    registry: SpecialistRegistry,
) -> bytes:
    rebuilt = build_specialist_result(
        registry,
        request=request,
        value=result.result_value,
        provenance=result.provenance,
    )
    if rebuilt != result:
        raise SpecialistValidationError(
            "specialist result identity/metadata mismatch"
        )
    operation = operation_for(
        registry,
        result.specialist_id,
        result.operation_id,
    )
    return _canonical_json_bytes(
        {
            "result_id": result.result_id,
            **_result_payload(
                request=request,
                operation=operation,
                value=result.result_value,
                provenance=result.provenance,
            ),
        }
    )


class SpecialistDispatcher:
    def __init__(
        self,
        registry: SpecialistRegistry,
        providers: Mapping[str, SpecialistProvider],
    ) -> None:
        self.registry = registry
        self.providers = dict(providers)
        self._verified_requests: dict[
            str,
            SpecialistRequest,
        ] = {}

    def execute(
        self,
        request: SpecialistRequest,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> SpecialistResult:
        cached = self._verified_requests.get(
            request.request_id
        )
        if cached != request:
            canonical_specialist_request_bytes(
                request,
                self.registry,
            )
            self._verified_requests[
                request.request_id
            ] = request
        if is_cancelled is not None and is_cancelled():
            raise SpecialistExecutionError(
                "specialist request cancelled before dispatch"
            )
        provider = self.providers.get(
            request.specialist_id
        )
        if provider is None:
            raise SpecialistExecutionError(
                f"specialist provider unavailable {request.specialist_id}"
            )
        if provider.specialist_id != request.specialist_id:
            raise SpecialistExecutionError(
                "specialist provider identity mismatch"
            )

        provider_result = provider.dispatch(
            request.operation_id,
            request.inputs,
        )
        result = build_specialist_result(
            self.registry,
            request=request,
            value=provider_result.value,
            provenance=provider_result.provenance,
        )
        if is_cancelled is not None and is_cancelled():
            raise SpecialistExecutionError(
                "specialist request cancelled after provider return"
            )
        return result


class InMemoryMemoryProvider:
    specialist_id = "memory"

    def __init__(
        self,
        records: Mapping[str, str],
        *,
        source_revision: str = "memory-v1",
    ) -> None:
        self._records = dict(records)
        self.source_revision = _safe_token(
            source_revision,
            "memory source_revision",
        )
        self.calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if operation_id != "read_token":
            raise SpecialistExecutionError(
                "memory provider operation forbidden"
            )
        if len(inputs) != 1 or not isinstance(inputs[0], str):
            raise SpecialistExecutionError(
                "memory provider input invalid"
            )
        self.calls += 1
        key = inputs[0]
        value = self._records.get(key)
        if value is None:
            raise SpecialistExecutionError(
                f"memory record not found {key}"
            )
        _safe_token(value, "memory value")
        return ProviderResult(
            value=value,
            provenance=SpecialistProvenance(
                source_id="memory.local",
                source_revision=self.source_revision,
                record_id=key,
            ),
        )


class MockEchoProvider:
    specialist_id = "mock"

    def __init__(self) -> None:
        self.calls = 0

    def dispatch(
        self,
        operation_id: str,
        inputs: tuple[object, ...],
    ) -> ProviderResult:
        if operation_id != "echo_u64":
            raise SpecialistExecutionError(
                "mock provider operation forbidden"
            )
        self.calls += 1
        return ProviderResult(
            value=inputs[0],
            provenance=SpecialistProvenance(
                source_id="mock.local",
                source_revision="mock-v1",
                record_id="echo",
            ),
        )
