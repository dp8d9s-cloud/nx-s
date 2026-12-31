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
from chax_pl_z3 import (
    SUM2_LIMIT,
    Z3SolverProvider,
    parse_sum2_problem,
)
from generate_chax_pl_android_invocation_fixture import build_invocation_plan


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_specialist_registry.json"

try:
    import z3 as _z3  # noqa: F401
    Z3_AVAILABLE = True
except ModuleNotFoundError:
    Z3_AVAILABLE = False


def registry():
    return load_specialist_registry(REGISTRY)


@unittest.skipUnless(Z3_AVAILABLE, "z3-solver runtime not installed")
class ChaXPlZ3ProviderTests(unittest.TestCase):
    def test_registry_declares_z3_as_pure_specialist(self):
        reg = registry()
        op = reg.by_key[("z3", "solve_sum2_token")]
        self.assertEqual("pure", op.authority)
        self.assertEqual("token", op.inputs[0].kind)
        self.assertEqual("token", op.result_kind)

    def test_parser_accepts_bounded_canonical_problem(self):
        parsed = parse_sum2_problem("sum2_t_10_m_7")
        self.assertEqual(10, parsed.target)
        self.assertEqual(7, parsed.max_value)
        self.assertEqual("sum2_t_10_m_7", parsed.token)

    def test_parser_rejects_malformed_problem_before_solver(self):
        provider = Z3SolverProvider()
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "unsupported or malformed",
        ):
            provider.dispatch(
                "solve_sum2_token",
                ("sum2_target_10_max_7",),
            )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.solver_calls)

    def test_parser_rejects_bound_exceeded_before_solver(self):
        provider = Z3SolverProvider()
        self.assertLess(SUM2_LIMIT, 99999)
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "bound exceeded",
        ):
            provider.dispatch(
                "solve_sum2_token",
                ("sum2_t_65536_m_7",),
            )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.solver_calls)

    def test_sat_problem_returns_deterministic_verified_result(self):
        reg = registry()
        provider = Z3SolverProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-Z3-SAT",
            node_id="Z3-1",
            specialist_id="z3",
            operation_id="solve_sum2_token",
            inputs=("sum2_t_10_m_7",),
        )
        result = SpecialistDispatcher(
            reg,
            {"z3": provider},
        ).execute(request)

        self.assertEqual("sat_x_3_y_7", result.result_value)
        self.assertEqual("token", result.result_kind)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual("z3.local", result.provenance.source_id)
        self.assertEqual(
            provider.source_revision,
            result.provenance.source_revision,
        )
        self.assertEqual(
            "sum2_t_10_m_7",
            result.provenance.record_id,
        )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(1, provider.solver_calls)
        self.assertEqual(64, len(request.request_id))
        self.assertEqual(64, len(result.result_id))

    def test_unsat_problem_returns_deterministic_token(self):
        reg = registry()
        provider = Z3SolverProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-Z3-UNSAT",
            node_id="Z3-2",
            specialist_id="z3",
            operation_id="solve_sum2_token",
            inputs=("sum2_t_15_m_7",),
        )
        result = SpecialistDispatcher(
            reg,
            {"z3": provider},
        ).execute(request)

        self.assertEqual("unsat", result.result_value)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual(1, provider.solver_calls)

    def test_repeated_sat_problem_has_stable_ids_and_value(self):
        reg = registry()
        provider_a = Z3SolverProvider()
        provider_b = Z3SolverProvider()
        request_a = build_specialist_request(
            reg,
            correlation_request_id="REQ-Z3-STABLE",
            node_id="Z3-3",
            specialist_id="z3",
            operation_id="solve_sum2_token",
            inputs=("sum2_t_10_m_7",),
        )
        request_b = build_specialist_request(
            reg,
            correlation_request_id="REQ-Z3-STABLE",
            node_id="Z3-3",
            specialist_id="z3",
            operation_id="solve_sum2_token",
            inputs=("sum2_t_10_m_7",),
        )
        result_a = SpecialistDispatcher(
            reg,
            {"z3": provider_a},
        ).execute(request_a)
        result_b = SpecialistDispatcher(
            reg,
            {"z3": provider_b},
        ).execute(request_b)

        self.assertEqual(request_a.request_id, request_b.request_id)
        self.assertEqual(result_a.result_id, result_b.result_id)
        self.assertEqual(result_a.result_value, result_b.result_value)

    def test_unknown_operation_fails_before_provider_dispatch(self):
        reg = registry()
        provider = Z3SolverProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-Z3-X",
                node_id="Z3-X",
                specialist_id="z3",
                operation_id="solve_arbitrary_smt",
                inputs=("sum2_t_10_m_7",),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.solver_calls)

    def test_non_token_input_fails_before_provider_dispatch(self):
        reg = registry()
        provider = Z3SolverProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "SAFE_TOKEN",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-Z3-BAD",
                node_id="Z3-BAD",
                specialist_id="z3",
                operation_id="solve_sum2_token",
                inputs=(10,),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.solver_calls)

    def test_cancel_before_dispatch_has_zero_solver_calls(self):
        reg = registry()
        provider = Z3SolverProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-Z3-CANCEL",
            node_id="Z3-C",
            specialist_id="z3",
            operation_id="solve_sum2_token",
            inputs=("sum2_t_10_m_7",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"z3": provider},
            ).execute(
                request,
                is_cancelled=lambda: True,
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.solver_calls)

    def test_memory_provider_contract_remains_unchanged(self):
        reg = registry()
        provider = InMemoryMemoryProvider({"home": "Sapporo"})
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM-UNCHANGED",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        result = SpecialistDispatcher(
            reg,
            {"memory": provider},
        ).execute(request)
        self.assertEqual("Sapporo", result.result_value)
        self.assertEqual("memory.local", result.provenance.source_id)
        self.assertEqual(1, provider.calls)

    def test_z3_provider_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        provider = Z3SolverProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-Z3-PLAN",
            node_id="Z3-P",
            specialist_id="z3",
            operation_id="solve_sum2_token",
            inputs=("sum2_t_10_m_7",),
        )
        SpecialistDispatcher(
            reg,
            {"z3": provider},
        ).execute(request)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
