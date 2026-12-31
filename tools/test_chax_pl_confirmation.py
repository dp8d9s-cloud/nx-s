import unittest
from pathlib import Path

from chax_pl_confirmation import (
    ConfirmationRequirementFactory,
    ConfirmationRequirementValidationError,
    canonical_confirmation_requirement_bytes,
    canonical_typed_args_bytes,
    typed_args_sha256,
)
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from generate_chax_pl_android_invocation_fixture import build_invocation_plan
from test_chax_pl_side_effects import (
    CHAX_REGISTRY,
    POLICY,
    TOOL_REGISTRY,
    CountingAdapter,
    side_effect_package,
)


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]


def factory():
    return ConfirmationRequirementFactory(
        policy_path=POLICY,
        chax_registry_path=CHAX_REGISTRY,
        tool_registry_path=TOOL_REGISTRY,
    )


class ChaXPlConfirmationRequirementTests(unittest.TestCase):
    def test_typed_args_are_canonical_and_deterministic(self):
        a = canonical_typed_args_bytes(
            ("token", "u64"),
            ("demo_app", 7),
        )
        b = canonical_typed_args_bytes(
            ("token", "u64"),
            ("demo_app", 7),
        )
        self.assertEqual(a, b)
        self.assertEqual(
            typed_args_sha256(
                ("token", "u64"),
                ("demo_app", 7),
            ),
            typed_args_sha256(
                ("token", "u64"),
                ("demo_app", 7),
            ),
        )

    def test_u64_is_canonical_decimal_string(self):
        payload = canonical_typed_args_bytes(
            ("u64",),
            (42,),
        ).decode("utf-8")
        self.assertIn('"type":"u64"', payload)
        self.assertIn('"value":"42"', payload)

    def test_invalid_typed_args_are_rejected(self):
        with self.assertRaisesRegex(
            ConfirmationRequirementValidationError,
            "must be u64",
        ):
            typed_args_sha256(
                ("u64",),
                ("42",),
            )

    def test_requirement_for_chax_side_effect_is_deterministic(self):
        first = factory().for_chax_pair(
            request_id="REQ-14",
            node_id="NODE-APP",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        second = factory().for_chax_pair(
            request_id="REQ-14",
            node_id="NODE-APP",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        self.assertEqual(first, second)
        self.assertEqual(
            canonical_confirmation_requirement_bytes(first),
            canonical_confirmation_requirement_bytes(second),
        )
        self.assertEqual("app.open_registered", first.tool_id)
        self.assertEqual("reversible_low", first.side_effect_class)
        self.assertEqual("required", first.confirmation)
        self.assertEqual((0x02, 0x01), first.chax_pair)

    def test_tool_only_side_effect_requirement_is_supported(self):
        requirement = factory().for_tool_id(
            request_id="REQ-QPU",
            node_id="NODE-QPU",
            tool_id="quantum.run_real",
            arg_types=("token", "u64"),
            args=("demo_backend", 100),
        )
        self.assertEqual("quantum.run_real", requirement.tool_id)
        self.assertEqual("hardware_cost", requirement.side_effect_class)
        self.assertIsNone(requirement.chax_pair)
        self.assertEqual("required", requirement.confirmation)

    def test_changing_args_changes_digest_and_requirement_id(self):
        f = factory()
        first = f.for_chax_pair(
            request_id="REQ-ARGS",
            node_id="NODE-APP",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        second = f.for_chax_pair(
            request_id="REQ-ARGS",
            node_id="NODE-APP",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("other_app",),
        )
        self.assertNotEqual(first.args_sha256, second.args_sha256)
        self.assertNotEqual(first.requirement_id, second.requirement_id)
        self.assertEqual(first.request_id, second.request_id)
        self.assertEqual(first.node_id, second.node_id)
        self.assertEqual(first.tool_id, second.tool_id)
        self.assertEqual(
            first.side_effect_class,
            second.side_effect_class,
        )
        self.assertEqual(first.confirmation, second.confirmation)
        self.assertEqual(first.policy_sha256, second.policy_sha256)
        self.assertEqual(first.chax_pair, second.chax_pair)

    def test_request_and_node_correlation_participate_in_identity(self):
        f = factory()
        base = dict(
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        a = f.for_chax_pair(
            request_id="REQ-A",
            node_id="NODE-A",
            **base,
        )
        b = f.for_chax_pair(
            request_id="REQ-B",
            node_id="NODE-A",
            **base,
        )
        c = f.for_chax_pair(
            request_id="REQ-A",
            node_id="NODE-B",
            **base,
        )
        self.assertNotEqual(a.requirement_id, b.requirement_id)
        self.assertNotEqual(a.requirement_id, c.requirement_id)

    def test_requirement_is_bound_to_policy_fingerprint(self):
        f = factory()
        requirement = f.for_chax_pair(
            request_id="REQ-POLICY",
            node_id="NODE-POLICY",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        self.assertEqual(f.policy_sha256, requirement.policy_sha256)
        self.assertEqual(64, len(requirement.policy_sha256))

    def test_read_capability_cannot_generate_requirement(self):
        with self.assertRaisesRegex(
            ConfirmationRequirementValidationError,
            "not a registered side effect",
        ):
            factory().for_chax_pair(
                request_id="REQ-READ",
                node_id="NODE-READ",
                namespace=0x01,
                action=0x16,
                arg_types=(),
                args=(),
            )

    def test_unknown_capability_cannot_generate_requirement(self):
        with self.assertRaisesRegex(
            ConfirmationRequirementValidationError,
            "not a registered side effect",
        ):
            factory().for_chax_pair(
                request_id="REQ-UNKNOWN",
                node_id="NODE-UNKNOWN",
                namespace=0x7F,
                action=0x7F,
                arg_types=(),
                args=(),
            )

    def test_unknown_tool_cannot_generate_requirement(self):
        with self.assertRaisesRegex(
            ConfirmationRequirementValidationError,
            "not a registered side effect",
        ):
            factory().for_tool_id(
                request_id="REQ-UNKNOWN",
                node_id="NODE-UNKNOWN",
                tool_id="unknown.tool",
                arg_types=(),
                args=(),
            )

    def test_bad_correlation_is_rejected(self):
        with self.assertRaisesRegex(
            ConfirmationRequirementValidationError,
            "request_id must be SAFE_TOKEN",
        ):
            factory().for_chax_pair(
                request_id="bad request!",
                node_id="NODE",
                namespace=0x02,
                action=0x01,
                arg_types=("token",),
                args=("demo_app",),
            )

    def test_requirement_generation_performs_zero_adapter_calls(self):
        adapter = CountingAdapter()
        before = list(adapter.calls)
        requirement = factory().for_chax_pair(
            request_id="REQ-ZERO",
            node_id="NODE-ZERO",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        self.assertTrue(requirement.requirement_id)
        self.assertEqual(before, adapter.calls)

    def test_requirement_does_not_authorize_execution(self):
        requirement = factory().for_chax_pair(
            request_id="REQ-DENY",
            node_id="NODE-DENY",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        self.assertEqual("required", requirement.confirmation)

        adapter = CountingAdapter()
        vm = ChaXReferenceVm.from_registry(
            CHAX_REGISTRY,
            capability_adapter=adapter,
            capability_type_validators={
                "registered_app_id": lambda value: isinstance(value, str)
            },
        )
        with self.assertRaisesRegex(
            ChaXVmTrap,
            "non-read capability forbidden",
        ):
            vm.execute_package_bytes(side_effect_package())
        self.assertEqual([], adapter.calls)

    def test_requirement_generation_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        factory().for_chax_pair(
            request_id="REQ-ID",
            node_id="NODE-ID",
            namespace=0x02,
            action=0x01,
            arg_types=("token",),
            args=("demo_app",),
        )
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
