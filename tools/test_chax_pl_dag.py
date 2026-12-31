import unittest
from pathlib import Path

from chax_pl_dag import (
    DagValidationError,
    InvocationEnvelope,
    InvocationNode,
    SequentialDagExecutor,
    canonical_envelope_bytes,
    deterministic_topological_order,
    envelope_id_for,
)
from chax_pl_invocation_plan import (
    InvocationPlanCache,
    compile_invocation_plan,
)
from chax_pl_vm import CapabilityResult, ChaXReferenceVm
from generate_chax_pl_android_invocation_fixture import (
    build_parameterized_program,
)


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


class BatteryAdapter:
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


def compiled_plan():
    return compile_invocation_plan(
        build_parameterized_program(),
        registry_path=REGISTRY,
    )


def envelope_for(plan_id):
    return InvocationEnvelope(
        request_id="REQ-001",
        parent_request_id="PARENT-0",
        nodes=(
            InvocationNode(
                "c",
                plan_id,
                args=(200, 2),
                dependencies=("b", "a"),
            ),
            InvocationNode(
                "b",
                plan_id,
                args=(0, 1),
            ),
            InvocationNode(
                "a",
                plan_id,
                args=(200, 1),
            ),
        ),
    )


class ChaXPlDagTests(unittest.TestCase):
    def test_canonical_identity_ignores_input_node_order(self):
        plan = compiled_plan()
        a = envelope_for(plan.plan_id)
        b = InvocationEnvelope(
            request_id=a.request_id,
            parent_request_id=a.parent_request_id,
            nodes=tuple(reversed(a.nodes)),
        )
        self.assertEqual(
            canonical_envelope_bytes(a),
            canonical_envelope_bytes(b),
        )
        self.assertEqual(envelope_id_for(a), envelope_id_for(b))

    def test_canonical_identity_ignores_dependency_order(self):
        plan = compiled_plan()
        a = envelope_for(plan.plan_id)
        c = a.nodes[0]
        changed_c = InvocationNode(
            c.node_id,
            c.plan_id,
            c.args,
            tuple(reversed(c.dependencies)),
        )
        b = InvocationEnvelope(
            request_id=a.request_id,
            parent_request_id=a.parent_request_id,
            nodes=(changed_c, *a.nodes[1:]),
        )
        self.assertEqual(envelope_id_for(a), envelope_id_for(b))

    def test_parent_request_id_participates_in_identity(self):
        plan = compiled_plan()
        a = envelope_for(plan.plan_id)
        b = InvocationEnvelope(
            request_id=a.request_id,
            parent_request_id="PARENT-1",
            nodes=a.nodes,
        )
        self.assertNotEqual(envelope_id_for(a), envelope_id_for(b))

    def test_duplicate_node_id_is_rejected(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode("a", plan.plan_id),
                InvocationNode("a", plan.plan_id),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "duplicate node_id"):
            deterministic_topological_order(envelope)

    def test_unknown_dependency_is_rejected(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode(
                    "a",
                    plan.plan_id,
                    dependencies=("missing",),
                ),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "unknown dependency"):
            deterministic_topological_order(envelope)

    def test_self_dependency_is_rejected(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode(
                    "a",
                    plan.plan_id,
                    dependencies=("a",),
                ),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "depend on itself"):
            deterministic_topological_order(envelope)

    def test_cycle_is_rejected_before_identity(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode(
                    "a",
                    plan.plan_id,
                    dependencies=("b",),
                ),
                InvocationNode(
                    "b",
                    plan.plan_id,
                    dependencies=("a",),
                ),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "cycle"):
            envelope_id_for(envelope)

    def test_ready_nodes_use_lexical_order(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode("z", plan.plan_id),
                InvocationNode(
                    "m",
                    plan.plan_id,
                    dependencies=("z",),
                ),
                InvocationNode("a", plan.plan_id),
            ),
        )
        self.assertEqual(
            ("a", "z", "m"),
            deterministic_topological_order(envelope),
        )

    def test_bad_request_id_is_rejected(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "bad request!",
            (InvocationNode("a", plan.plan_id),),
        )
        with self.assertRaisesRegex(DagValidationError, "SAFE_TOKEN"):
            deterministic_topological_order(envelope)

    def test_bad_plan_id_is_rejected(self):
        envelope = InvocationEnvelope(
            "REQ",
            (InvocationNode("a", "NOT-A-PLAN-ID"),),
        )
        with self.assertRaisesRegex(DagValidationError, "SHA-256"):
            deterministic_topological_order(envelope)

    def test_boolean_arg_is_rejected_structurally(self):
        plan = compiled_plan()
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode(
                    "a",
                    plan.plan_id,
                    args=(True, 1),
                ),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "boolean"):
            deterministic_topological_order(envelope)

    def test_unknown_plan_fails_before_any_capability_call(self):
        plan = compiled_plan()
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDagExecutor(
            vm=vm,
            plan_resolver=lambda plan_id: None,
            capability_adapter=adapter,
        )
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode(
                    "a",
                    plan.plan_id,
                    args=(200, 1),
                ),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "unknown PlanID"):
            executor.execute(envelope)
        self.assertEqual([], adapter.calls)

    def test_invalid_later_node_args_fail_before_first_node_executes(self):
        plan = compiled_plan()
        cache = InvocationPlanCache()
        cached = cache.get_or_compile(
            build_parameterized_program(),
            registry_path=REGISTRY,
        ).plan
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDagExecutor(
            vm=vm,
            plan_resolver=cache.get_by_plan_id,
            capability_adapter=adapter,
        )
        envelope = InvocationEnvelope(
            "REQ",
            (
                InvocationNode(
                    "a",
                    cached.plan_id,
                    args=(200, 1),
                ),
                InvocationNode(
                    "b",
                    cached.plan_id,
                    args=("bad", 1),
                    dependencies=("a",),
                ),
            ),
        )
        with self.assertRaisesRegex(DagValidationError, "must be u64"):
            executor.execute(envelope)
        self.assertEqual([], adapter.calls)

    def test_dependency_order_results_and_traces_are_correlated(self):
        plan = compiled_plan()
        cache = InvocationPlanCache()
        cache._plans[plan.plan_id] = plan
        cache._source_to_plan[plan.source_key] = plan.plan_id

        adapter = BatteryAdapter("73")
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDagExecutor(
            vm=vm,
            plan_resolver=cache.get_by_plan_id,
            capability_adapter=adapter,
        )
        result = executor.execute(envelope_for(plan.plan_id))

        self.assertEqual(("a", "b", "c"), result.execution_order)
        self.assertEqual(
            [74, 73, 75],
            [item.return_value for item in result.node_results],
        )
        self.assertEqual(
            ["REQ-001", "REQ-001", "REQ-001"],
            [item.request_id for item in result.node_results],
        )
        self.assertEqual(
            ["a", "b", "c"],
            [item.node_id for item in result.node_results],
        )
        self.assertEqual(
            [0, 1, 2],
            [item.execution_index for item in result.node_results],
        )
        self.assertEqual(3, len(result.capability_trace))
        self.assertEqual(
            ["a", "b", "c"],
            [trace.node_id for trace in result.capability_trace],
        )
        self.assertEqual(
            ["REQ-001"] * 3,
            [trace.request_id for trace in result.capability_trace],
        )
        self.assertEqual(
            [0, 0, 0],
            [trace.call_index for trace in result.capability_trace],
        )
        self.assertEqual(
            [(0x01, 0x16, ())] * 3,
            adapter.calls,
        )

    def test_node_trace_is_attached_to_its_result(self):
        plan = compiled_plan()
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDagExecutor(
            vm=vm,
            plan_resolver=lambda plan_id: (
                plan if plan_id == plan.plan_id else None
            ),
            capability_adapter=adapter,
        )
        result = executor.execute(envelope_for(plan.plan_id))
        for node_result in result.node_results:
            self.assertEqual(1, len(node_result.capability_trace))
            trace = node_result.capability_trace[0]
            self.assertEqual(node_result.node_id, trace.node_id)
            self.assertEqual(node_result.request_id, trace.request_id)

    def test_repeated_execute_returns_only_current_envelope_trace(self):
        plan = compiled_plan()
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDagExecutor(
            vm=vm,
            plan_resolver=lambda plan_id: (
                plan if plan_id == plan.plan_id else None
            ),
            capability_adapter=adapter,
        )
        first = executor.execute(envelope_for(plan.plan_id))
        second_envelope = InvocationEnvelope(
            "REQ-002",
            (
                InvocationNode(
                    "one",
                    plan.plan_id,
                    args=(200, 1),
                ),
            ),
        )
        second = executor.execute(second_envelope)

        self.assertEqual(3, len(first.capability_trace))
        self.assertEqual(1, len(second.capability_trace))
        self.assertEqual("REQ-002", second.capability_trace[0].request_id)
        self.assertEqual("one", second.capability_trace[0].node_id)

    def test_vm_verified_package_cache_is_shared_across_nodes(self):
        plan = compiled_plan()
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDagExecutor(
            vm=vm,
            plan_resolver=lambda plan_id: (
                plan if plan_id == plan.plan_id else None
            ),
            capability_adapter=adapter,
        )
        executor.execute(envelope_for(plan.plan_id))
        stats = vm.cache_stats()
        self.assertEqual(1, stats["package_misses"])
        self.assertEqual(2, stats["package_hits"])


if __name__ == "__main__":
    unittest.main()
