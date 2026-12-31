import unittest
from pathlib import Path

from chax_pl_ortools import (
    CAPACITY_LIMIT,
    ORToolsOptimizationProvider,
    VALUE_LIMIT,
    WEIGHT_LIMIT,
    parse_knap2_problem,
)
from chax_pl_specialist import (
    InMemoryMemoryProvider,
    SpecialistDispatcher,
    SpecialistExecutionError,
    SpecialistValidationError,
    build_specialist_request,
    load_specialist_registry,
)
from generate_chax_pl_android_invocation_fixture import build_invocation_plan


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_specialist_registry.json"

try:
    import ortools as _ortools  # noqa: F401
    ORTOOLS_AVAILABLE = True
except ModuleNotFoundError:
    ORTOOLS_AVAILABLE = False


def registry():
    return load_specialist_registry(REGISTRY)


@unittest.skipUnless(
    ORTOOLS_AVAILABLE,
    "ortools runtime not installed",
)
class ChaXPlORToolsProviderTests(unittest.TestCase):
    def test_registry_declares_ortools_as_pure_specialist(self):
        op = registry().by_key[
            ("ortools", "solve_knap2_token")
        ]
        self.assertEqual("pure", op.authority)
        self.assertEqual("token", op.inputs[0].kind)
        self.assertEqual("token", op.result_kind)

    def test_parser_accepts_bounded_problem(self):
        parsed = parse_knap2_problem(
            "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1"
        )
        self.assertEqual(
            (8, 5, 7, 4, 5, 1),
            (
                parsed.v1,
                parsed.w1,
                parsed.v2,
                parsed.w2,
                parsed.capacity,
                parsed.k,
            ),
        )

    def test_malformed_problem_fails_before_optimizer(self):
        provider = ORToolsOptimizationProvider()
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "unsupported or malformed",
        ):
            provider.dispatch(
                "solve_knap2_token",
                ("arbitrary_model",),
            )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.optimizer_calls)

    def test_out_of_bound_value_fails_before_optimizer(self):
        provider = ORToolsOptimizationProvider()
        self.assertLess(VALUE_LIMIT, 9999)
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "value bound exceeded",
        ):
            provider.dispatch(
                "solve_knap2_token",
                ("knap2_v1_4096_w1_1_v2_1_w2_1_cap_2_k_1",),
            )
        self.assertEqual(0, provider.optimizer_calls)

    def test_out_of_bound_weight_fails_before_optimizer(self):
        provider = ORToolsOptimizationProvider()
        self.assertLess(WEIGHT_LIMIT, 9999)
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "weight bound exceeded",
        ):
            provider.dispatch(
                "solve_knap2_token",
                ("knap2_v1_1_w1_4096_v2_1_w2_1_cap_2_k_1",),
            )
        self.assertEqual(0, provider.optimizer_calls)

    def test_out_of_bound_capacity_fails_before_optimizer(self):
        provider = ORToolsOptimizationProvider()
        self.assertLess(CAPACITY_LIMIT, 99999)
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "capacity bound exceeded",
        ):
            provider.dispatch(
                "solve_knap2_token",
                ("knap2_v1_1_w1_1_v2_1_w2_1_cap_8191_k_1",),
            )
        self.assertEqual(0, provider.optimizer_calls)

    def test_optimal_problem_returns_verified_deterministic_result(self):
        reg = registry()
        provider = ORToolsOptimizationProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-OPT",
            node_id="OR-1",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
            ),
        )
        result = SpecialistDispatcher(
            reg,
            {"ortools": provider},
        ).execute(request)

        self.assertEqual(
            "opt_x1_1_x2_0_value_8_weight_5",
            result.result_value,
        )
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual(
            "ortools.local",
            result.provenance.source_id,
        )
        self.assertEqual(
            provider.source_revision,
            result.provenance.source_revision,
        )
        self.assertEqual(
            "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
            result.provenance.record_id,
        )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(1, provider.optimizer_calls)

    def test_infeasible_problem_returns_deterministic_token(self):
        reg = registry()
        provider = ORToolsOptimizationProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-INF",
            node_id="OR-2",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_7_w2_4_cap_8_k_2",
            ),
        )
        result = SpecialistDispatcher(
            reg,
            {"ortools": provider},
        ).execute(request)
        self.assertEqual("infeasible", result.result_value)
        self.assertEqual(1, provider.optimizer_calls)

    def test_equal_value_tie_break_prefers_item1_deterministically(self):
        reg = registry()
        provider = ORToolsOptimizationProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-TIE",
            node_id="OR-3",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_8_w2_4_cap_5_k_1",
            ),
        )
        result = SpecialistDispatcher(
            reg,
            {"ortools": provider},
        ).execute(request)
        self.assertEqual(
            "opt_x1_1_x2_0_value_8_weight_5",
            result.result_value,
        )

    def test_repeated_problem_has_stable_ids_and_value(self):
        reg = registry()
        req_a = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-STABLE",
            node_id="OR-4",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
            ),
        )
        req_b = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-STABLE",
            node_id="OR-4",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
            ),
        )
        res_a = SpecialistDispatcher(
            reg,
            {"ortools": ORToolsOptimizationProvider()},
        ).execute(req_a)
        res_b = SpecialistDispatcher(
            reg,
            {"ortools": ORToolsOptimizationProvider()},
        ).execute(req_b)
        self.assertEqual(req_a.request_id, req_b.request_id)
        self.assertEqual(res_a.result_id, res_b.result_id)
        self.assertEqual(res_a.result_value, res_b.result_value)

    def test_unknown_operation_fails_before_provider_dispatch(self):
        reg = registry()
        provider = ORToolsOptimizationProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-OR-X",
                node_id="OR-X",
                specialist_id="ortools",
                operation_id="solve_arbitrary_model",
                inputs=(
                    "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
                ),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.optimizer_calls)

    def test_cancel_before_dispatch_has_zero_optimizer_calls(self):
        reg = registry()
        provider = ORToolsOptimizationProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-CANCEL",
            node_id="OR-C",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
            ),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"ortools": provider},
            ).execute(
                request,
                is_cancelled=lambda: True,
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.optimizer_calls)

    def test_prior_specialist_entries_remain_available(self):
        reg = registry()
        for key in (
            ("memory", "read_token"),
            ("mock", "echo_u64"),
            ("z3", "solve_sum2_token"),
            ("sympy", "simplify_eval_linear_token"),
        ):
            self.assertIn(key, reg.by_key)
        memory = InMemoryMemoryProvider({"home": "Sapporo"})
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM-V18",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        res = SpecialistDispatcher(
            reg,
            {"memory": memory},
        ).execute(req)
        self.assertEqual("Sapporo", res.result_value)

    def test_ortools_provider_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-OR-PLAN",
            node_id="OR-P",
            specialist_id="ortools",
            operation_id="solve_knap2_token",
            inputs=(
                "knap2_v1_8_w1_5_v2_7_w2_4_cap_5_k_1",
            ),
        )
        SpecialistDispatcher(
            reg,
            {"ortools": ORToolsOptimizationProvider()},
        ).execute(req)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
