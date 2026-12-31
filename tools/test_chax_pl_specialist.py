import unittest
from dataclasses import replace
from pathlib import Path

from chax_pl_specialist import (
    InMemoryMemoryProvider,
    MockEchoProvider,
    ProviderResult,
    SpecialistDispatcher,
    SpecialistExecutionError,
    SpecialistProvenance,
    SpecialistValidationError,
    build_specialist_request,
    build_specialist_result,
    canonical_specialist_request_bytes,
    canonical_specialist_result_bytes,
    load_specialist_registry,
)
from generate_chax_pl_android_invocation_fixture import build_invocation_plan


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_specialist_registry.json"


def registry():
    return load_specialist_registry(REGISTRY)


class BadResultProvider:
    specialist_id = "memory"

    def __init__(self):
        self.calls = 0

    def dispatch(self, operation_id, inputs):
        self.calls += 1
        return ProviderResult(
            value=123,
            provenance=SpecialistProvenance(
                source_id="memory.local",
                source_revision="bad-v1",
                record_id="home",
            ),
        )


class BadIdentityProvider:
    specialist_id = "other"

    def dispatch(self, operation_id, inputs):
        raise AssertionError("must not dispatch")


class BadProvenanceProvider:
    specialist_id = "memory"

    def __init__(self):
        self.calls = 0

    def dispatch(self, operation_id, inputs):
        self.calls += 1
        return ProviderResult(
            value="Sapporo",
            provenance=SpecialistProvenance(
                source_id="bad source!",
                source_revision="v1",
                record_id="home",
            ),
        )


class ChaXPlSpecialistContractTests(unittest.TestCase):
    def test_registry_is_deterministic_and_authority_limited(self):
        a = registry()
        b = registry()
        self.assertEqual(a, b)
        by_key = a.by_key
        self.assertEqual(
            {"read_only", "pure"},
            {item.authority for item in a.operations},
        )
        self.assertEqual(
            "read_only",
            by_key[("memory", "read_token")].authority,
        )
        self.assertEqual(
            "pure",
            by_key[("mock", "echo_u64")].authority,
        )

    def test_memory_request_identity_and_serialization_are_deterministic(self):
        reg = registry()
        a = build_specialist_request(
            reg,
            correlation_request_id="REQ-15",
            node_id="MEM-1",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        b = build_specialist_request(
            reg,
            correlation_request_id="REQ-15",
            node_id="MEM-1",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        self.assertEqual(a, b)
        self.assertEqual(
            canonical_specialist_request_bytes(a, reg),
            canonical_specialist_request_bytes(b, reg),
        )
        self.assertEqual(64, len(a.request_id))

    def test_changing_typed_input_changes_request_identity(self):
        reg = registry()
        a = build_specialist_request(
            reg,
            correlation_request_id="REQ-15",
            node_id="MEM-1",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        b = build_specialist_request(
            reg,
            correlation_request_id="REQ-15",
            node_id="MEM-1",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("work",),
        )
        self.assertNotEqual(a.request_id, b.request_id)
        self.assertEqual(a.specialist_id, b.specialist_id)
        self.assertEqual(a.operation_id, b.operation_id)

    def test_unknown_specialist_and_operation_fail_closed(self):
        reg = registry()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-X",
                node_id="N",
                specialist_id="unknown",
                operation_id="read_token",
                inputs=("home",),
            )
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-X",
                node_id="N",
                specialist_id="memory",
                operation_id="write_token",
                inputs=("home",),
            )

    def test_invalid_input_fails_before_provider_dispatch(self):
        reg = registry()
        provider = InMemoryMemoryProvider({"home": "Sapporo"})
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "SAFE_TOKEN",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-X",
                node_id="N",
                specialist_id="memory",
                operation_id="read_token",
                inputs=("bad key!",),
            )
        self.assertEqual(0, provider.calls)

    def test_memory_read_returns_verified_typed_result_with_provenance(self):
        reg = registry()
        provider = InMemoryMemoryProvider(
            {"home": "Sapporo"},
            source_revision="mem-r1",
        )
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM",
            node_id="MEM-READ",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        result = SpecialistDispatcher(
            reg,
            {"memory": provider},
        ).execute(request)

        self.assertEqual("Sapporo", result.result_value)
        self.assertEqual("token", result.result_kind)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual("memory.local", result.provenance.source_id)
        self.assertEqual("mem-r1", result.provenance.source_revision)
        self.assertEqual("home", result.provenance.record_id)
        self.assertEqual(request.request_id, result.specialist_request_id)
        self.assertEqual(1, provider.calls)
        self.assertEqual(64, len(result.result_id))

    def test_result_identity_and_serialization_are_deterministic(self):
        reg = registry()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-R",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        provenance = SpecialistProvenance(
            source_id="memory.local",
            source_revision="mem-r1",
            record_id="home",
        )
        a = build_specialist_result(
            reg,
            request=request,
            value="Sapporo",
            provenance=provenance,
        )
        b = build_specialist_result(
            reg,
            request=request,
            value="Sapporo",
            provenance=provenance,
        )
        self.assertEqual(a, b)
        self.assertEqual(
            canonical_specialist_result_bytes(a, request, reg),
            canonical_specialist_result_bytes(b, request, reg),
        )

    def test_mock_provider_uses_same_envelope_shape_without_schema_drift(self):
        reg = registry()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-MOCK",
            node_id="MOCK-1",
            specialist_id="mock",
            operation_id="echo_u64",
            inputs=(42,),
        )
        provider = MockEchoProvider()
        result = SpecialistDispatcher(
            reg,
            {"mock": provider},
        ).execute(request)

        self.assertEqual(42, result.result_value)
        self.assertEqual("u64", result.result_kind)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual(request.request_id, result.specialist_request_id)
        self.assertEqual("mock.local", result.provenance.source_id)
        self.assertEqual(1, provider.calls)

    def test_provider_result_type_is_verified_before_acceptance(self):
        reg = registry()
        provider = BadResultProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-BAD",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "specialist result invalid",
        ):
            SpecialistDispatcher(
                reg,
                {"memory": provider},
            ).execute(request)
        self.assertEqual(1, provider.calls)

    def test_bad_provenance_is_rejected_after_provider_return(self):
        reg = registry()
        provider = BadProvenanceProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-BADPROV",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "provenance source_id",
        ):
            SpecialistDispatcher(
                reg,
                {"memory": provider},
            ).execute(request)
        self.assertEqual(1, provider.calls)

    def test_provider_identity_mismatch_fails_before_dispatch(self):
        reg = registry()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-ID",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "identity mismatch",
        ):
            SpecialistDispatcher(
                reg,
                {"memory": BadIdentityProvider()},
            ).execute(request)

    def test_tampered_request_id_is_rejected_before_dispatch(self):
        reg = registry()
        provider = InMemoryMemoryProvider({"home": "Sapporo"})
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-TAMPER",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        tampered = replace(
            request,
            request_id="0" * 64,
        )
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "request_id mismatch",
        ):
            SpecialistDispatcher(
                reg,
                {"memory": provider},
            ).execute(tampered)
        self.assertEqual(0, provider.calls)

    def test_tampered_result_identity_is_rejected(self):
        reg = registry()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-TAMPER-R",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        result = build_specialist_result(
            reg,
            request=request,
            value="Sapporo",
            provenance=SpecialistProvenance(
                source_id="memory.local",
                source_revision="mem-r1",
                record_id="home",
            ),
        )
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "identity/metadata mismatch",
        ):
            canonical_specialist_result_bytes(
                replace(result, result_id="0" * 64),
                request,
                reg,
            )

    def test_cancellation_before_dispatch_has_zero_provider_calls(self):
        reg = registry()
        provider = InMemoryMemoryProvider({"home": "Sapporo"})
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-CANCEL",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"memory": provider},
            ).execute(
                request,
                is_cancelled=lambda: True,
            )
        self.assertEqual(0, provider.calls)

    def test_cancellation_after_provider_return_rejects_result(self):
        reg = registry()
        provider = InMemoryMemoryProvider({"home": "Sapporo"})
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-CANCEL2",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        checks = iter((False, True))
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled after provider return",
        ):
            SpecialistDispatcher(
                reg,
                {"memory": provider},
            ).execute(
                request,
                is_cancelled=lambda: next(checks),
            )
        self.assertEqual(1, provider.calls)

    def test_memory_provider_has_no_write_operation(self):
        reg = registry()
        self.assertNotIn(
            ("memory", "write_token"),
            reg.by_key,
        )
        self.assertEqual(
            [("memory", "read_token")],
            [
                key
                for key in reg.by_key
                if key[0] == "memory"
            ],
        )

    def test_specialist_contract_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-PLAN",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        SpecialistDispatcher(
            reg,
            {
                "memory": InMemoryMemoryProvider(
                    {"home": "Sapporo"}
                )
            },
        ).execute(request)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
