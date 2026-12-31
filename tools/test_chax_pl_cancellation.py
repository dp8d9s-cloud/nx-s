import unittest
from hashlib import sha256
from pathlib import Path

from chax_pl_cancellation import (
    CancellationControl,
    CancellationValidationError,
    CooperativeDataflowExecutor,
)
from chax_pl_compiler import (
    ConstantIR,
    FunctionIR,
    IRInstruction,
    ModuleIR,
    PackageIR,
    compile_package_ir,
)
from chax_pl_data import TYPE_UTF8
from chax_pl_dataflow import (
    DataflowEnvelope,
    DataflowNode,
    LiteralArg,
    ResultArg,
    SequentialDataflowExecutor,
    TypedInvocationPlan,
)
from chax_pl_invocation import InvocationSchema
from chax_pl_invocation_plan import (
    InvocationPlan,
    build_invocation_compatibility,
    invocation_plan_id_for,
)
from chax_pl_vm import CapabilityResult, ChaXReferenceVm
from generate_chax_pl_android_dataflow_fixture import (
    build_typed_plans,
)


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def checkpoint_capability_plan() -> TypedInvocationPlan:
    package = compile_package_ir(
        PackageIR(
            module=ModuleIR(
                entry_function_id=0,
                functions=(
                    FunctionIR(
                        function_id=0,
                        arg_count=0,
                        register_count=2,
                        instructions=(
                            IRInstruction(
                                "CAP_CALL",
                                (0, 0x01, 0x16, 0, 0),
                            ),
                            IRInstruction("VERIFY", (0,)),
                            IRInstruction("CHECKPOINT", (123,)),
                            IRInstruction(
                                "RESULT_DELTA_GET",
                                (1, 0, 1),
                            ),
                            IRInstruction(
                                "TOKEN_TO_U64",
                                (1, 1),
                            ),
                            IRInstruction("RET", (1,)),
                        ),
                    ),
                ),
            ),
            constants=(
                ConstantIR(1, TYPE_UTF8, "bat"),
            ),
        ),
        registry_path=REGISTRY,
    )
    schema = InvocationSchema(())
    compatibility = build_invocation_compatibility(REGISTRY)
    plan_id = invocation_plan_id_for(
        package,
        schema,
        compatibility,
    )
    base = InvocationPlan(
        plan_id=plan_id,
        source_key="checkpoint-source-v11",
        package=package,
        schema=schema,
        compatibility=compatibility,
        package_sha256=sha256(package).hexdigest(),
    )
    return TypedInvocationPlan(
        plan=base,
        result_kind="u64",
    )


class BatteryAdapter:
    def __init__(
        self,
        *,
        level="73",
        cancellation=None,
        cancel_on_call=None,
    ):
        self.level = level
        self.cancellation = cancellation
        self.cancel_on_call = cancel_on_call
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        if (
            self.cancellation is not None
            and self.cancel_on_call == len(self.calls)
        ):
            self.cancellation.cancel("ADAPTER")
        return CapabilityResult(
            result_code=0,
            confidence=255,
            delta={"bat": self.level},
            namespace=namespace,
            action=action,
        )


def resolver_for(*plans):
    mapping = {
        plan.plan_id: plan
        for plan in plans
    }
    return mapping.get


def battery_node(node_id, plan, *, limit=200, bias=1):
    return DataflowNode(
        node_id=node_id,
        plan_id=plan.plan_id,
        args=(
            LiteralArg(limit),
            LiteralArg(bias),
        ),
    )


class ChaXPlCancellationTests(unittest.TestCase):
    def test_cancellation_id_must_be_safe_token(self):
        with self.assertRaisesRegex(
            CancellationValidationError,
            "SAFE_TOKEN",
        ):
            CancellationControl("bad cancellation!")

    def test_cancellation_reason_must_be_safe_token(self):
        control = CancellationControl("CANCEL-1")
        with self.assertRaisesRegex(
            CancellationValidationError,
            "SAFE_TOKEN",
        ):
            control.cancel("bad reason!")

    def test_first_cancel_wins(self):
        control = CancellationControl("CANCEL-1")
        control.cancel("FIRST")
        control.cancel("SECOND")
        self.assertTrue(control.cancelled)
        self.assertEqual("FIRST", control.reason)

    def test_cancel_before_first_node_has_zero_capability_calls(self):
        battery, _, _ = build_typed_plans()
        control = CancellationControl("CANCEL-BEFORE")
        control.cancel("USER")
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = CooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(battery),
            capability_adapter=adapter,
        )
        envelope = DataflowEnvelope(
            request_id="REQ-BEFORE",
            nodes=(
                battery_node("a", battery),
            ),
        )

        result = executor.execute(
            envelope,
            cancellation=control,
        )

        self.assertTrue(result.cancelled)
        self.assertEqual((), result.completed_order)
        self.assertEqual((), result.node_results)
        self.assertEqual((), result.capability_trace)
        status = result.cancellation
        self.assertIsNotNone(status)
        self.assertEqual("CANCEL-BEFORE", status.cancellation_id)
        self.assertEqual("REQ-BEFORE", status.request_id)
        self.assertEqual("a", status.node_id)
        self.assertIsNone(status.checkpoint_id)
        self.assertEqual("before_node", status.stage)
        self.assertEqual("USER", status.reason)
        self.assertEqual((), status.completed_nodes)
        self.assertEqual([], adapter.calls)

    def test_cancel_between_nodes_stops_all_later_nodes(self):
        battery, _, _ = build_typed_plans()
        control = CancellationControl("CANCEL-BETWEEN")
        adapter = BatteryAdapter(
            cancellation=control,
            cancel_on_call=1,
        )
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = CooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(battery),
            capability_adapter=adapter,
        )
        envelope = DataflowEnvelope(
            request_id="REQ-BETWEEN",
            nodes=(
                battery_node("b", battery),
                battery_node("a", battery),
                battery_node("c", battery),
            ),
        )

        result = executor.execute(
            envelope,
            cancellation=control,
        )

        self.assertTrue(result.cancelled)
        self.assertEqual(
            ("a", "b", "c"),
            result.planned_order,
        )
        self.assertEqual(("a",), result.completed_order)
        self.assertEqual(
            [74],
            [item.return_value for item in result.node_results],
        )
        self.assertEqual(1, len(result.capability_trace))
        self.assertEqual("a", result.capability_trace[0].node_id)
        self.assertEqual(
            [(0x01, 0x16, ())],
            adapter.calls,
        )
        status = result.cancellation
        self.assertEqual("b", status.node_id)
        self.assertEqual("before_node", status.stage)
        self.assertEqual("ADAPTER", status.reason)
        self.assertEqual(("a",), status.completed_nodes)

    def test_checkpoint_cancel_aborts_active_node_and_correlates(self):
        plan = checkpoint_capability_plan()
        control = CancellationControl("CANCEL-CP")
        adapter = BatteryAdapter(
            cancellation=control,
            cancel_on_call=1,
        )
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = CooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(plan),
            capability_adapter=adapter,
        )
        envelope = DataflowEnvelope(
            request_id="REQ-CP",
            nodes=(
                DataflowNode(
                    node_id="cp",
                    plan_id=plan.plan_id,
                    args=(),
                ),
                DataflowNode(
                    node_id="later",
                    plan_id=plan.plan_id,
                    args=(),
                    dependencies=("cp",),
                ),
            ),
        )

        result = executor.execute(
            envelope,
            cancellation=control,
        )

        self.assertTrue(result.cancelled)
        self.assertEqual((), result.completed_order)
        self.assertEqual((), result.node_results)
        self.assertEqual(1, len(result.capability_trace))
        trace = result.capability_trace[0]
        self.assertEqual("REQ-CP", trace.request_id)
        self.assertEqual("cp", trace.node_id)
        self.assertEqual(0, trace.call_index)
        self.assertEqual(0x01, trace.namespace)
        self.assertEqual(0x16, trace.action)
        self.assertEqual(
            [(0x01, 0x16, ())],
            adapter.calls,
        )
        status = result.cancellation
        self.assertEqual("CANCEL-CP", status.cancellation_id)
        self.assertEqual("REQ-CP", status.request_id)
        self.assertEqual("cp", status.node_id)
        self.assertEqual(123, status.checkpoint_id)
        self.assertEqual("checkpoint", status.stage)
        self.assertEqual("ADAPTER", status.reason)
        self.assertEqual((), status.completed_nodes)

    def test_existing_checkpoint_sink_is_preserved_when_not_cancelled(self):
        plan = checkpoint_capability_plan()
        checkpoints = []
        control = CancellationControl("CANCEL-NONE")
        adapter = BatteryAdapter(level="73")
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
            checkpoint_sink=checkpoints.append,
        )
        executor = CooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(plan),
            capability_adapter=adapter,
        )
        envelope = DataflowEnvelope(
            request_id="REQ-NORMAL",
            nodes=(
                DataflowNode(
                    node_id="cp",
                    plan_id=plan.plan_id,
                    args=(),
                ),
            ),
        )

        result = executor.execute(
            envelope,
            cancellation=control,
        )

        self.assertFalse(result.cancelled)
        self.assertIsNone(result.cancellation)
        self.assertEqual(("cp",), result.completed_order)
        self.assertEqual(73, result.node_results[0].return_value)
        self.assertEqual([123], checkpoints)
        self.assertEqual(
            [(0x01, 0x16, ())],
            adapter.calls,
        )

    def test_uncancelled_semantics_match_v10_executor(self):
        battery, add, _ = build_typed_plans()
        envelope = DataflowEnvelope(
            request_id="REQ-PARITY",
            nodes=(
                DataflowNode(
                    node_id="b",
                    plan_id=add.plan_id,
                    args=(
                        # v1.0 accepted typed result flow
                        # source node result is u64
                        ResultArg("a"),
                        LiteralArg(2),
                    ),
                    dependencies=("a",),
                ),
                battery_node("a", battery, limit=200, bias=1),
            ),
        )

        base_adapter = BatteryAdapter(level="73")
        base_vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=base_adapter,
        )
        base = SequentialDataflowExecutor(
            vm=base_vm,
            plan_resolver=resolver_for(battery, add),
            capability_adapter=base_adapter,
        ).execute(envelope)

        coop_adapter = BatteryAdapter(level="73")
        coop_vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=coop_adapter,
        )
        coop = CooperativeDataflowExecutor(
            vm=coop_vm,
            plan_resolver=resolver_for(battery, add),
            capability_adapter=coop_adapter,
        ).execute(
            envelope,
            cancellation=CancellationControl("CANCEL-PARITY"),
        )

        self.assertFalse(coop.cancelled)
        self.assertEqual(base.execution_order, coop.planned_order)
        self.assertEqual(
            [item.return_value for item in base.node_results],
            [item.return_value for item in coop.node_results],
        )
        self.assertEqual(
            base.capability_trace,
            coop.capability_trace,
        )
        self.assertEqual(base_adapter.calls, coop_adapter.calls)

    def test_control_can_be_reused_for_already_cancelled_requests(self):
        battery, _, _ = build_typed_plans()
        control = CancellationControl("CANCEL-REUSE")
        control.cancel()
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = CooperativeDataflowExecutor(
            vm=vm,
            plan_resolver=resolver_for(battery),
            capability_adapter=adapter,
        )
        envelope = DataflowEnvelope(
            request_id="REQ-REUSE",
            nodes=(battery_node("a", battery),),
        )
        first = executor.execute(
            envelope,
            cancellation=control,
        )
        second = executor.execute(
            envelope,
            cancellation=control,
        )
        self.assertTrue(first.cancelled)
        self.assertTrue(second.cancelled)
        self.assertEqual([], adapter.calls)


if __name__ == "__main__":
    unittest.main()
