import unittest
from pathlib import Path

from chax_pl_cancellation import CancellationControl
from chax_pl_dataflow import (
    DataflowEnvelope,
    DataflowNode,
    LiteralArg,
    ResultArg,
)
from chax_pl_grants import (
    CapabilityGrantValidationError,
    GrantEnforcingCapabilityAdapter,
    GrantedCooperativeDataflowExecutor,
    preflight_node_grants,
    registry_read_capabilities,
    required_read_capabilities,
)
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap
from generate_chax_pl_android_dataflow_fixture import build_typed_plans


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"
BATTERY_CAP = (0x01, 0x16)
SIDE_EFFECT_CAP = (0x02, 0x01)


class CountingAdapter:
    def __init__(self, level="73"):
        self.level = level
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return CapabilityResult(
            result_code=0,
            confidence=255,
            delta={"bat": self.level},
            namespace=namespace,
            action=action,
        )


def resolver_for(*plans):
    mapping = {plan.plan_id: plan for plan in plans}
    return mapping.get


def battery_node(node_id, plan):
    return DataflowNode(
        node_id=node_id,
        plan_id=plan.plan_id,
        args=(
            LiteralArg(200),
            LiteralArg(1),
        ),
    )


class ChaXPlGrantTests(unittest.TestCase):
    def test_registry_read_set_excludes_side_effect(self):
        reads = registry_read_capabilities(REGISTRY)
        self.assertIn(BATTERY_CAP, reads)
        self.assertNotIn(SIDE_EFFECT_CAP, reads)

    def test_required_capabilities_are_package_derived_and_deterministic(self):
        battery, add, token = build_typed_plans()
        first = required_read_capabilities(
            battery,
            registry_path=REGISTRY,
        )
        second = required_read_capabilities(
            battery,
            registry_path=REGISTRY,
        )
        self.assertEqual(frozenset({BATTERY_CAP}), first)
        self.assertEqual(first, second)
        self.assertEqual(
            frozenset(),
            required_read_capabilities(
                add,
                registry_path=REGISTRY,
            ),
        )
        self.assertEqual(
            frozenset(),
            required_read_capabilities(
                token,
                registry_path=REGISTRY,
            ),
        )

    def test_missing_grant_fails_preflight(self):
        battery, _, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-MISSING",
            nodes=(battery_node("a", battery),),
        )
        with self.assertRaisesRegex(
            CapabilityGrantValidationError,
            "missing capability grant",
        ):
            preflight_node_grants(
                envelope,
                plans={"a": battery},
                node_grants={},
                registry_path=REGISTRY,
            )

    def test_insufficient_grant_fails_preflight(self):
        battery, _, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-INSUFFICIENT",
            nodes=(battery_node("a", battery),),
        )
        with self.assertRaisesRegex(
            CapabilityGrantValidationError,
            "missing required capability",
        ):
            preflight_node_grants(
                envelope,
                plans={"a": battery},
                node_grants={"a": frozenset()},
                registry_path=REGISTRY,
            )

    def test_pure_node_requires_explicit_empty_grant(self):
        _, add, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-PURE",
            nodes=(
                DataflowNode(
                    node_id="p",
                    plan_id=add.plan_id,
                    args=(
                        LiteralArg(1),
                        LiteralArg(2),
                    ),
                ),
            ),
        )
        with self.assertRaisesRegex(
            CapabilityGrantValidationError,
            "pure node requires empty grant",
        ):
            preflight_node_grants(
                envelope,
                plans={"p": add},
                node_grants={"p": {BATTERY_CAP}},
                registry_path=REGISTRY,
            )

    def test_side_effect_grant_is_rejected(self):
        battery, _, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-SIDE",
            nodes=(battery_node("a", battery),),
        )
        with self.assertRaisesRegex(
            CapabilityGrantValidationError,
            "non-read or unknown",
        ):
            preflight_node_grants(
                envelope,
                plans={"a": battery},
                node_grants={
                    "a": {BATTERY_CAP, SIDE_EFFECT_CAP},
                },
                registry_path=REGISTRY,
            )

    def test_unknown_grant_node_is_rejected(self):
        battery, _, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-UNKNOWN",
            nodes=(battery_node("a", battery),),
        )
        with self.assertRaisesRegex(
            CapabilityGrantValidationError,
            "unknown node",
        ):
            preflight_node_grants(
                envelope,
                plans={"a": battery},
                node_grants={
                    "a": {BATTERY_CAP},
                    "ghost": frozenset(),
                },
                registry_path=REGISTRY,
            )

    def test_valid_grants_preserve_v11_dataflow_semantics(self):
        battery, add, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-GOOD",
            nodes=(
                DataflowNode(
                    node_id="b",
                    plan_id=add.plan_id,
                    args=(
                        ResultArg("a"),
                        LiteralArg(2),
                    ),
                    dependencies=("a",),
                ),
                battery_node("a", battery),
            ),
        )
        adapter = CountingAdapter(level="73")
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = GrantedCooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(battery, add),
            registry_path=REGISTRY,
            capability_adapter=adapter,
        )
        result = executor.execute(
            envelope,
            node_grants={
                "a": {BATTERY_CAP},
                "b": frozenset(),
            },
            cancellation=CancellationControl("CANCEL-GOOD"),
        )

        self.assertFalse(result.cancelled)
        self.assertEqual(
            ("a", "b"),
            result.execution.completed_order,
        )
        self.assertEqual(
            [74, 76],
            [
                item.return_value
                for item in result.execution.node_results
            ],
        )
        self.assertEqual(
            [(0x01, 0x16, ())],
            adapter.calls,
        )
        self.assertEqual(
            (
                ("a", (BATTERY_CAP,)),
                ("b", ()),
            ),
            result.grants.required_by_node,
        )

    def test_grant_failure_happens_before_any_capability_call(self):
        battery, add, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-FAILCLOSED",
            nodes=(
                DataflowNode(
                    node_id="b",
                    plan_id=add.plan_id,
                    args=(
                        ResultArg("a"),
                        LiteralArg(2),
                    ),
                    dependencies=("a",),
                ),
                battery_node("a", battery),
            ),
        )
        adapter = CountingAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = GrantedCooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(battery, add),
            registry_path=REGISTRY,
            capability_adapter=adapter,
        )
        with self.assertRaisesRegex(
            CapabilityGrantValidationError,
            "missing required capability",
        ):
            executor.execute(
                envelope,
                node_grants={
                    "a": frozenset(),
                    "b": frozenset(),
                },
                cancellation=CancellationControl(
                    "CANCEL-FAILCLOSED"
                ),
            )
        self.assertEqual([], adapter.calls)

    def test_runtime_adapter_blocks_ungranted_call_before_delegate(self):
        inner = CountingAdapter()
        adapter = GrantEnforcingCapabilityAdapter(
            inner,
            node_grants={"pure": frozenset()},
            global_read_capabilities=registry_read_capabilities(
                REGISTRY
            ),
        )
        adapter.begin_node("pure")
        with self.assertRaisesRegex(
            ChaXVmTrap,
            "runtime capability grant rejected",
        ):
            adapter.call(0x01, 0x16, ())
        adapter.end_node()
        self.assertEqual([], inner.calls)

    def test_runtime_adapter_blocks_side_effect_before_delegate(self):
        inner = CountingAdapter()
        adapter = GrantEnforcingCapabilityAdapter(
            inner,
            node_grants={"x": frozenset()},
            global_read_capabilities=registry_read_capabilities(
                REGISTRY
            ),
        )
        adapter.begin_node("x")
        with self.assertRaisesRegex(
            ChaXVmTrap,
            "non-read or unknown",
        ):
            adapter.call(0x02, 0x01, ())
        adapter.end_node()
        self.assertEqual([], inner.calls)

    def test_cancellation_before_first_node_remains_compatible(self):
        battery, _, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-CANCEL",
            nodes=(battery_node("a", battery),),
        )
        control = CancellationControl("CANCEL-V12")
        control.cancel("USER")
        adapter = CountingAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = GrantedCooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(battery),
            registry_path=REGISTRY,
            capability_adapter=adapter,
        )
        result = executor.execute(
            envelope,
            node_grants={"a": {BATTERY_CAP}},
            cancellation=control,
        )
        self.assertTrue(result.cancelled)
        self.assertEqual((), result.execution.completed_order)
        self.assertEqual([], adapter.calls)

    def test_grants_do_not_change_plan_id(self):
        battery, _, _ = build_typed_plans()
        original = battery.plan_id
        envelope = DataflowEnvelope(
            request_id="REQ-ID",
            nodes=(battery_node("a", battery),),
        )
        preflight_node_grants(
            envelope,
            plans={"a": battery},
            node_grants={"a": {BATTERY_CAP}},
            registry_path=REGISTRY,
        )
        preflight_node_grants(
            envelope,
            plans={"a": battery},
            node_grants={
                "a": {
                    BATTERY_CAP,
                    (0x01, 0x14),
                }
            },
            registry_path=REGISTRY,
        )
        self.assertEqual(original, battery.plan_id)


if __name__ == "__main__":
    unittest.main()
