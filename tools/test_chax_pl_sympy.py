import unittest
from pathlib import Path

from chax_pl_specialist import (
    InMemoryMemoryProvider,
    SpecialistDispatcher,
    SpecialistExecutionError,
    SpecialistValidationError,
    build_specialist_request,
    load_specialist_registry,
)
from chax_pl_sympy import (
    LINEAR_LIMIT,
    SymPyAlgebraProvider,
    parse_linear_problem,
)
from generate_chax_pl_android_invocation_fixture import build_invocation_plan


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_specialist_registry.json"

try:
    import sympy as _sympy  # noqa: F401
    SYMPY_AVAILABLE = True
except ModuleNotFoundError:
    SYMPY_AVAILABLE = False


def registry():
    return load_specialist_registry(REGISTRY)


@unittest.skipUnless(SYMPY_AVAILABLE, "sympy runtime not installed")
class ChaXPlSymPyProviderTests(unittest.TestCase):
    def test_registry_declares_sympy_as_pure_specialist(self):
        op = registry().by_key[
            ("sympy", "simplify_eval_linear_token")
        ]
        self.assertEqual("pure", op.authority)
        self.assertEqual("token", op.inputs[0].kind)
        self.assertEqual("token", op.result_kind)

    def test_parser_accepts_bounded_problem(self):
        parsed = parse_linear_problem(
            "lin2_a_2_b_3_c_4_x_5"
        )
        self.assertEqual((2, 3, 4, 5), (
            parsed.a,
            parsed.b,
            parsed.c,
            parsed.x_value,
        ))

    def test_malformed_problem_fails_before_sympy(self):
        provider = SymPyAlgebraProvider()
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "unsupported or malformed",
        ):
            provider.dispatch(
                "simplify_eval_linear_token",
                ("eval_os_system",),
            )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.sympy_calls)

    def test_out_of_bound_problem_fails_before_sympy(self):
        provider = SymPyAlgebraProvider()
        self.assertLess(LINEAR_LIMIT, 4096)
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "bound exceeded",
        ):
            provider.dispatch(
                "simplify_eval_linear_token",
                ("lin2_a_4096_b_1_c_1_x_1",),
            )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.sympy_calls)

    def test_simplify_and_evaluate_returns_verified_result(self):
        reg = registry()
        provider = SymPyAlgebraProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-SP-SAT",
            node_id="SP-1",
            specialist_id="sympy",
            operation_id="simplify_eval_linear_token",
            inputs=("lin2_a_2_b_3_c_4_x_5",),
        )
        result = SpecialistDispatcher(
            reg,
            {"sympy": provider},
        ).execute(request)

        self.assertEqual(
            "lin_c_5_k_4_v_29",
            result.result_value,
        )
        self.assertEqual("token", result.result_kind)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual(
            "sympy.local",
            result.provenance.source_id,
        )
        self.assertEqual(
            provider.source_revision,
            result.provenance.source_revision,
        )
        self.assertEqual(
            "lin2_a_2_b_3_c_4_x_5",
            result.provenance.record_id,
        )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(1, provider.sympy_calls)
        self.assertEqual(64, len(request.request_id))
        self.assertEqual(64, len(result.result_id))

    def test_zero_coefficients_are_deterministic(self):
        reg = registry()
        provider = SymPyAlgebraProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-SP-ZERO",
            node_id="SP-2",
            specialist_id="sympy",
            operation_id="simplify_eval_linear_token",
            inputs=("lin2_a_0_b_0_c_7_x_4095",),
        )
        result = SpecialistDispatcher(
            reg,
            {"sympy": provider},
        ).execute(request)
        self.assertEqual(
            "lin_c_0_k_7_v_7",
            result.result_value,
        )

    def test_repeated_problem_has_stable_ids_and_value(self):
        reg = registry()
        req_a = build_specialist_request(
            reg,
            correlation_request_id="REQ-SP-STABLE",
            node_id="SP-3",
            specialist_id="sympy",
            operation_id="simplify_eval_linear_token",
            inputs=("lin2_a_2_b_3_c_4_x_5",),
        )
        req_b = build_specialist_request(
            reg,
            correlation_request_id="REQ-SP-STABLE",
            node_id="SP-3",
            specialist_id="sympy",
            operation_id="simplify_eval_linear_token",
            inputs=("lin2_a_2_b_3_c_4_x_5",),
        )
        res_a = SpecialistDispatcher(
            reg,
            {"sympy": SymPyAlgebraProvider()},
        ).execute(req_a)
        res_b = SpecialistDispatcher(
            reg,
            {"sympy": SymPyAlgebraProvider()},
        ).execute(req_b)
        self.assertEqual(req_a.request_id, req_b.request_id)
        self.assertEqual(res_a.result_id, res_b.result_id)
        self.assertEqual(res_a.result_value, res_b.result_value)

    def test_unknown_operation_fails_before_provider_dispatch(self):
        reg = registry()
        provider = SymPyAlgebraProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-SP-X",
                node_id="SP-X",
                specialist_id="sympy",
                operation_id="eval_python",
                inputs=("lin2_a_2_b_3_c_4_x_5",),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.sympy_calls)

    def test_non_token_input_fails_before_provider_dispatch(self):
        reg = registry()
        provider = SymPyAlgebraProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "SAFE_TOKEN",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-SP-BAD",
                node_id="SP-BAD",
                specialist_id="sympy",
                operation_id="simplify_eval_linear_token",
                inputs=(42,),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.sympy_calls)

    def test_cancel_before_dispatch_has_zero_sympy_calls(self):
        reg = registry()
        provider = SymPyAlgebraProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-SP-CANCEL",
            node_id="SP-C",
            specialist_id="sympy",
            operation_id="simplify_eval_linear_token",
            inputs=("lin2_a_2_b_3_c_4_x_5",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"sympy": provider},
            ).execute(
                request,
                is_cancelled=lambda: True,
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.sympy_calls)

    def test_memory_and_z3_registry_entries_remain_present(self):
        reg = registry()
        self.assertIn(("memory", "read_token"), reg.by_key)
        self.assertIn(
            ("z3", "solve_sum2_token"),
            reg.by_key,
        )
        provider = InMemoryMemoryProvider({"home": "Sapporo"})
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM-V17",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        res = SpecialistDispatcher(
            reg,
            {"memory": provider},
        ).execute(req)
        self.assertEqual("Sapporo", res.result_value)

    def test_sympy_provider_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-SP-PLAN",
            node_id="SP-P",
            specialist_id="sympy",
            operation_id="simplify_eval_linear_token",
            inputs=("lin2_a_2_b_3_c_4_x_5",),
        )
        SpecialistDispatcher(
            reg,
            {"sympy": SymPyAlgebraProvider()},
        ).execute(req)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
