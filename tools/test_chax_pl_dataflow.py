import unittest
from pathlib import Path

from chax_pl_dataflow import (
    DataflowEnvelope,
    DataflowNode,
    DataflowValidationError,
    LiteralArg,
    ResultArg,
    SequentialDataflowExecutor,
    TypedInvocationPlan,
    TypedInvocationPlanCache,
    canonical_dataflow_bytes,
    compile_typed_invocation_plan,
    dataflow_envelope_id,
    preflight_dataflow,
)
from chax_pl_hir import NamedReadHIR, VerifiedReadHIR
from chax_pl_hir_arith import ArithHIR
from chax_pl_hir_expr import CompareHIR
from chax_pl_hir_invoke import (
    NamedParameterHIR,
    ParameterizedProgramHIR,
)
from chax_pl_dag import DagExecutionError
from chax_pl_vm import CapabilityResult, ChaXReferenceVm
from generate_chax_pl_android_invocation_fixture import (
    build_parameterized_program,
)


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def passthrough_u64_program():
    return ParameterizedProgramHIR(
        parameters=(NamedParameterHIR("x", "u64"),),
        reads=(),
        literals=(),
        expressions=(
            CompareHIR("ok", "x", "eq", right_name="x"),
        ),
        condition_name="ok",
        then_name="x",
        else_name="x",
    )


def add_u64_program():
    return ParameterizedProgramHIR(
        parameters=(
            NamedParameterHIR("base", "u64"),
            NamedParameterHIR("bias", "u64"),
        ),
        reads=(),
        literals=(),
        expressions=(
            ArithHIR("sum", "add", "base", right_name="bias"),
            CompareHIR("ok", "sum", "eq", right_name="sum"),
        ),
        condition_name="ok",
        then_name="sum",
        else_name="sum",
    )


def passthrough_token_program():
    return ParameterizedProgramHIR(
        parameters=(NamedParameterHIR("tok", "token"),),
        reads=(),
        literals=(),
        expressions=(
            CompareHIR("ok", "tok", "eq", right_name="tok"),
        ),
        condition_name="ok",
        then_name="tok",
        else_name="tok",
    )


def bool_result_program():
    return ParameterizedProgramHIR(
        parameters=(NamedParameterHIR("x", "u64"),),
        reads=(),
        literals=(),
        expressions=(
            CompareHIR("lt", "x", "lt", right_literal=10),
        ),
        condition_name="lt",
        then_name="lt",
        else_name="lt",
    )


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


class ChaXPlDataflowTests(unittest.TestCase):
    def typed_cache(self):
        cache = TypedInvocationPlanCache()
        source = cache.get_or_compile(
            passthrough_u64_program(),
            registry_path=REGISTRY,
        ).plan
        add = cache.get_or_compile(
            add_u64_program(),
            registry_path=REGISTRY,
        ).plan
        token = cache.get_or_compile(
            passthrough_token_program(),
            registry_path=REGISTRY,
        ).plan
        boolean = cache.get_or_compile(
            bool_result_program(),
            registry_path=REGISTRY,
        ).plan
        return cache, source, add, token, boolean

    def test_compiler_derives_result_kinds(self):
        self.assertEqual(
            "u64",
            compile_typed_invocation_plan(
                passthrough_u64_program(),
                registry_path=REGISTRY,
            ).result_kind,
        )
        self.assertEqual(
            "token",
            compile_typed_invocation_plan(
                passthrough_token_program(),
                registry_path=REGISTRY,
            ).result_kind,
        )
        self.assertEqual(
            "bool",
            compile_typed_invocation_plan(
                bool_result_program(),
                registry_path=REGISTRY,
            ).result_kind,
        )

    def test_literal_arg_wrapper_is_canonically_compatible_with_raw_literal(self):
        cache, source, _, _, _ = self.typed_cache()
        raw = DataflowEnvelope(
            "REQ",
            (
                DataflowNode(
                    "a",
                    source.plan_id,
                    args=(40,),
                ),
            ),
        )
        wrapped = DataflowEnvelope(
            "REQ",
            (
                DataflowNode(
                    "a",
                    source.plan_id,
                    args=(LiteralArg(40),),
                ),
            ),
        )
        self.assertEqual(
            canonical_dataflow_bytes(raw),
            canonical_dataflow_bytes(wrapped),
        )
        self.assertEqual(
            dataflow_envelope_id(raw),
            dataflow_envelope_id(wrapped),
        )

    def test_result_reference_changes_identity(self):
        cache, source, add, _, _ = self.typed_cache()
        literal = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", source.plan_id, args=(40,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(40, 2),
                    dependencies=("a",),
                ),
            ),
        )
        bound = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", source.plan_id, args=(40,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=("a",),
                ),
            ),
        )
        self.assertNotEqual(
            dataflow_envelope_id(literal),
            dataflow_envelope_id(bound),
        )

    def test_input_node_order_does_not_change_identity(self):
        cache, source, add, _, _ = self.typed_cache()
        nodes = (
            DataflowNode("a", source.plan_id, args=(40,)),
            DataflowNode(
                "b",
                add.plan_id,
                args=(ResultArg("a"), 2),
                dependencies=("a",),
            ),
        )
        a = DataflowEnvelope("REQ", nodes)
        b = DataflowEnvelope("REQ", tuple(reversed(nodes)))
        self.assertEqual(
            dataflow_envelope_id(a),
            dataflow_envelope_id(b),
        )

    def test_result_ref_must_target_existing_node(self):
        cache, source, add, _, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", source.plan_id, args=(40,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("missing"), 2),
                    dependencies=("a",),
                ),
            ),
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "unknown result reference",
        ):
            preflight_dataflow(
                envelope,
                plan_resolver=cache.get_by_plan_id,
            )

    def test_result_ref_must_be_declared_dependency(self):
        cache, source, add, _, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", source.plan_id, args=(40,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=(),
                ),
            ),
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "not a declared dependency",
        ):
            preflight_dataflow(
                envelope,
                plan_resolver=cache.get_by_plan_id,
            )

    def test_token_result_cannot_bind_to_u64_arg(self):
        cache, _, add, token, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", token.plan_id, args=("ON",)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=("a",),
                ),
            ),
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "result kind token does not match destination kind u64",
        ):
            preflight_dataflow(
                envelope,
                plan_resolver=cache.get_by_plan_id,
            )

    def test_bool_result_cannot_bind_to_u64_arg(self):
        cache, _, add, _, boolean = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", boolean.plan_id, args=(1,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=("a",),
                ),
            ),
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "result kind bool does not match destination kind u64",
        ):
            preflight_dataflow(
                envelope,
                plan_resolver=cache.get_by_plan_id,
            )

    def test_literal_type_mismatch_is_rejected_preflight(self):
        cache, source, _, _, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode(
                    "a",
                    source.plan_id,
                    args=("bad",),
                ),
            ),
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "must be u64",
        ):
            preflight_dataflow(
                envelope,
                plan_resolver=cache.get_by_plan_id,
            )

    def test_multi_hop_u64_dataflow_executes_without_recompile(self):
        cache = TypedInvocationPlanCache()
        source = cache.get_or_compile(
            passthrough_u64_program(),
            registry_path=REGISTRY,
        ).plan
        add = cache.get_or_compile(
            add_u64_program(),
            registry_path=REGISTRY,
        ).plan
        envelope = DataflowEnvelope(
            "REQ-FLOW",
            (
                DataflowNode(
                    "c",
                    add.plan_id,
                    args=(ResultArg("b"), 1),
                    dependencies=("b",),
                ),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=("a",),
                ),
                DataflowNode(
                    "a",
                    source.plan_id,
                    args=(40,),
                ),
            ),
        )
        vm = ChaXReferenceVm()
        executor = SequentialDataflowExecutor(
            vm=vm,
            plan_resolver=cache.get_by_plan_id,
        )
        result = executor.execute(envelope)

        self.assertEqual(("a", "b", "c"), result.execution_order)
        self.assertEqual(
            [40, 42, 43],
            [item.return_value for item in result.node_results],
        )
        self.assertEqual(2, cache.compiles)
        self.assertEqual(2, vm.cache_stats()["package_misses"])
        self.assertEqual(1, vm.cache_stats()["package_hits"])

    def test_dataflow_preserves_request_and_node_correlation(self):
        cache, source, add, _, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ-FLOW",
            (
                DataflowNode("a", source.plan_id, args=(40,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=("a",),
                ),
            ),
        )
        result = SequentialDataflowExecutor(
            vm=ChaXReferenceVm(),
            plan_resolver=cache.get_by_plan_id,
        ).execute(envelope)
        self.assertEqual(
            ["REQ-FLOW", "REQ-FLOW"],
            [item.request_id for item in result.node_results],
        )
        self.assertEqual(
            ["a", "b"],
            [item.node_id for item in result.node_results],
        )

    def test_late_invalid_literal_rejects_before_battery_source_executes(self):
        cache = TypedInvocationPlanCache()
        battery = cache.get_or_compile(
            build_parameterized_program(),
            registry_path=REGISTRY,
        ).plan
        add = cache.get_or_compile(
            add_u64_program(),
            registry_path=REGISTRY,
        ).plan
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode(
                    "a",
                    battery.plan_id,
                    args=(200, 1),
                ),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=("bad", 2),
                    dependencies=("a",),
                ),
            ),
        )
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        executor = SequentialDataflowExecutor(
            vm=vm,
            plan_resolver=cache.get_by_plan_id,
            capability_adapter=adapter,
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "must be u64",
        ):
            executor.execute(envelope)
        self.assertEqual([], adapter.calls)

    def test_runtime_result_kind_metadata_is_revalidated(self):
        base = compile_typed_invocation_plan(
            passthrough_u64_program(),
            registry_path=REGISTRY,
        )
        lied = TypedInvocationPlan(
            plan=base.plan,
            result_kind="token",
        )
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode(
                    "a",
                    lied.plan_id,
                    args=(40,),
                ),
            ),
        )
        executor = SequentialDataflowExecutor(
            vm=ChaXReferenceVm(),
            plan_resolver=lambda plan_id: (
                lied if plan_id == lied.plan_id else None
            ),
        )
        with self.assertRaisesRegex(
            DagExecutionError,
            "non-token result",
        ):
            executor.execute(envelope)

    def test_result_reference_to_dependency_with_matching_token_kind(self):
        cache, _, _, token, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ-TOKEN",
            (
                DataflowNode(
                    "a",
                    token.plan_id,
                    args=("ON",),
                ),
                DataflowNode(
                    "b",
                    token.plan_id,
                    args=(ResultArg("a"),),
                    dependencies=("a",),
                ),
            ),
        )
        result = SequentialDataflowExecutor(
            vm=ChaXReferenceVm(),
            plan_resolver=cache.get_by_plan_id,
        ).execute(envelope)
        self.assertEqual(
            ["ON", "ON"],
            [item.return_value for item in result.node_results],
        )

    def test_direct_dependency_rule_allows_multi_hop_not_skip_hop(self):
        cache, source, add, _, _ = self.typed_cache()
        envelope = DataflowEnvelope(
            "REQ",
            (
                DataflowNode("a", source.plan_id, args=(40,)),
                DataflowNode(
                    "b",
                    add.plan_id,
                    args=(ResultArg("a"), 2),
                    dependencies=("a",),
                ),
                DataflowNode(
                    "c",
                    add.plan_id,
                    args=(ResultArg("a"), 1),
                    dependencies=("b",),
                ),
            ),
        )
        with self.assertRaisesRegex(
            DataflowValidationError,
            "not a declared dependency",
        ):
            preflight_dataflow(
                envelope,
                plan_resolver=cache.get_by_plan_id,
            )


if __name__ == "__main__":
    unittest.main()
