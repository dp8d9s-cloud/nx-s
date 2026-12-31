import ast
import unittest
from pathlib import Path

from chax_pl_quantum_router import (
    BENEFIT_MAX,
    BUDGET_MS_MAX,
    DEPTH_MAX,
    NEED_MS_MAX,
    QUBIT_MAX,
    QuantumRouterProvider,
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
SOURCE = Path(__file__).resolve().parent / "chax_pl_quantum_router.py"


def registry():
    return load_specialist_registry(REGISTRY)


class ChaXPlQuantumRouterTests(unittest.TestCase):
    def test_registry_declares_quantum_router_as_pure(self):
        op = registry().by_key[
            ("quantum_router", "route_workload_token")
        ]
        self.assertEqual("pure", op.authority)
        self.assertEqual("token", op.inputs[0].kind)
        self.assertEqual("token", op.result_kind)

    def test_source_has_no_qpu_network_or_process_dependency(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        forbidden_modules = {
            "qiskit",
            "qiskit_ibm_runtime",
            "ibm_cloud_sdk_core",
            "requests",
            "httpx",
            "urllib",
            "socket",
            "subprocess",
        }
        forbidden_calls = {
            "open",
            "eval",
            "exec",
            "compile",
            "__import__",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(
                        alias.name.split(".")[0],
                        forbidden_modules,
                    )
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    self.assertNotIn(
                        node.module.split(".")[0],
                        forbidden_modules,
                    )
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
            ):
                self.assertNotIn(
                    node.func.id,
                    forbidden_calls,
                )

    def _execute(self, evidence):
        reg = registry()
        provider = QuantumRouterProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21",
            node_id="QR-1",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=(evidence,),
        )
        result = SpecialistDispatcher(
            reg,
            {"quantum_router": provider},
        ).execute(req)
        return req, result, provider

    def test_low_benefit_routes_classical(self):
        _, result, provider = self._execute(
            "qroute_b_40_q_10_d_100_avail_600000_need_1000"
        )
        self.assertEqual("classical", result.result_value)
        self.assertEqual(1, provider.route_calls)

    def test_single_qubit_routes_classical(self):
        _, result, _ = self._execute(
            "qroute_b_90_q_1_d_50_avail_600000_need_1000"
        )
        self.assertEqual("classical", result.result_value)

    def test_eligible_workload_routes_quantum_candidate(self):
        req, result, provider = self._execute(
            "qroute_b_90_q_10_d_100_avail_600000_need_1000"
        )
        self.assertEqual(
            "quantum_candidate",
            result.result_value,
        )
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual(
            "quantum.router",
            result.provenance.source_id,
        )
        self.assertEqual(
            "qrouter-v2.1",
            result.provenance.source_revision,
        )
        self.assertEqual(
            "qroute_b_90_q_10_d_100_avail_600000_need_1000",
            result.provenance.record_id,
        )
        self.assertEqual(req.request_id, result.specialist_request_id)
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(1, provider.route_calls)

    def test_insufficient_budget_routes_fallback(self):
        _, result, _ = self._execute(
            "qroute_b_90_q_10_d_100_avail_500_need_1000"
        )
        self.assertEqual("fallback", result.result_value)

    def test_too_many_qubits_routes_fallback(self):
        _, result, _ = self._execute(
            "qroute_b_90_q_21_d_100_avail_600000_need_1000"
        )
        self.assertEqual("fallback", result.result_value)

    def test_too_deep_routes_fallback(self):
        _, result, _ = self._execute(
            "qroute_b_90_q_10_d_201_avail_600000_need_1000"
        )
        self.assertEqual("fallback", result.result_value)

    def test_malformed_evidence_fails_before_route(self):
        reg = registry()
        provider = QuantumRouterProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-BAD",
            node_id="QR-B",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=("send_to_ibm_now",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "unsupported or malformed",
        ):
            SpecialistDispatcher(
                reg,
                {"quantum_router": provider},
            ).execute(req)
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.route_calls)

    def test_benefit_bound_fails_before_route(self):
        reg = registry()
        provider = QuantumRouterProvider()
        self.assertLess(BENEFIT_MAX, 101)
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-B1",
            node_id="QR-B1",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=("qroute_b_101_q_10_d_100_avail_1000_need_500",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "benefit bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"quantum_router": provider},
            ).execute(req)
        self.assertEqual(0, provider.route_calls)

    def test_qubit_bound_fails_before_route(self):
        reg = registry()
        provider = QuantumRouterProvider()
        self.assertEqual(127, QUBIT_MAX)
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-B2",
            node_id="QR-B2",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=("qroute_b_90_q_0_d_100_avail_1000_need_500",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "qubit bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"quantum_router": provider},
            ).execute(req)
        self.assertEqual(0, provider.route_calls)

    def test_depth_bound_fails_before_route(self):
        reg = registry()
        provider = QuantumRouterProvider()
        self.assertLess(DEPTH_MAX, 10001)
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-B3",
            node_id="QR-B3",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=("qroute_b_90_q_10_d_10001_avail_1000_need_500",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "depth bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"quantum_router": provider},
            ).execute(req)
        self.assertEqual(0, provider.route_calls)

    def test_budget_and_need_bounds_fail_before_route(self):
        reg = registry()
        self.assertLess(BUDGET_MS_MAX, 600001)
        self.assertLess(NEED_MS_MAX, 600001)
        for evidence, message in (
            (
                "qroute_b_90_q_10_d_100_avail_600001_need_500",
                "budget bound exceeded",
            ),
            (
                "qroute_b_90_q_10_d_100_avail_1000_need_600001",
                "need bound exceeded",
            ),
        ):
            provider = QuantumRouterProvider()
            req = build_specialist_request(
                reg,
                correlation_request_id="REQ-Q21-B4",
                node_id="QR-B4",
                specialist_id="quantum_router",
                operation_id="route_workload_token",
                inputs=(evidence,),
            )
            with self.assertRaisesRegex(
                SpecialistExecutionError,
                message,
            ):
                SpecialistDispatcher(
                    reg,
                    {"quantum_router": provider},
                ).execute(req)
            self.assertEqual(0, provider.route_calls)

    def test_repeated_candidate_has_stable_ids(self):
        reg = registry()
        evidence = (
            "qroute_b_90_q_10_d_100_avail_600000_need_1000"
        )
        req_a = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-STABLE",
            node_id="QR-S",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=(evidence,),
        )
        req_b = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-STABLE",
            node_id="QR-S",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=(evidence,),
        )
        res_a = SpecialistDispatcher(
            reg,
            {"quantum_router": QuantumRouterProvider()},
        ).execute(req_a)
        res_b = SpecialistDispatcher(
            reg,
            {"quantum_router": QuantumRouterProvider()},
        ).execute(req_b)
        self.assertEqual(req_a.request_id, req_b.request_id)
        self.assertEqual(res_a.result_id, res_b.result_id)
        self.assertEqual(res_a.result_value, res_b.result_value)

    def test_unknown_operation_fails_before_provider_dispatch(self):
        reg = registry()
        provider = QuantumRouterProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-Q21-X",
                node_id="QR-X",
                specialist_id="quantum_router",
                operation_id="submit_qpu_job",
                inputs=("qroute_b_90_q_10_d_100_avail_1000_need_500",),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.route_calls)

    def test_cancel_before_dispatch_has_zero_calls(self):
        reg = registry()
        provider = QuantumRouterProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-C",
            node_id="QR-C",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=("qroute_b_90_q_10_d_100_avail_1000_need_500",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"quantum_router": provider},
            ).execute(req, is_cancelled=lambda: True)
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.route_calls)

    def test_prior_specialists_remain_registered(self):
        reg = registry()
        for key in (
            ("memory", "read_token"),
            ("z3", "solve_sum2_token"),
            ("sympy", "simplify_eval_linear_token"),
            ("ortools", "solve_knap2_token"),
            ("python", "clamp_u64"),
            ("verifier", "judge_min3_token"),
        ):
            self.assertIn(key, reg.by_key)
        memory = InMemoryMemoryProvider({"home": "Sapporo"})
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM-Q21",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        self.assertEqual(
            "Sapporo",
            SpecialistDispatcher(
                reg,
                {"memory": memory},
            ).execute(req).result_value,
        )

    def test_quantum_router_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-Q21-PLAN",
            node_id="QR-P",
            specialist_id="quantum_router",
            operation_id="route_workload_token",
            inputs=("qroute_b_90_q_10_d_100_avail_1000_need_500",),
        )
        SpecialistDispatcher(
            reg,
            {"quantum_router": QuantumRouterProvider()},
        ).execute(req)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
