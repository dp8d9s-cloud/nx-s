import ast
import unittest
from pathlib import Path

from chax_pl_python_pure import (
    PURE_U64_LIMIT,
    PythonPureProvider,
    SORT4_LIMIT,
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
SOURCE = Path(__file__).resolve().parent / "chax_pl_python_pure.py"


def registry():
    return load_specialist_registry(REGISTRY)


class ChaXPlPythonPureProviderTests(unittest.TestCase):
    def test_registry_declares_python_pure_operations(self):
        reg = registry()
        clamp = reg.by_key[("python", "clamp_u64")]
        sort4 = reg.by_key[("python", "sort4_token")]
        self.assertEqual("pure", clamp.authority)
        self.assertEqual(
            ("u64", "u64", "u64"),
            tuple(item.kind for item in clamp.inputs),
        )
        self.assertEqual("u64", clamp.result_kind)
        self.assertEqual("token", sort4.inputs[0].kind)
        self.assertEqual("token", sort4.result_kind)

    def test_source_ast_contains_no_forbidden_dynamic_code_or_io_calls(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        forbidden_names = {
            "eval",
            "exec",
            "compile",
            "__import__",
            "open",
            "input",
        }
        forbidden_attrs = {
            "system",
            "popen",
            "run",
            "Popen",
            "socket",
            "urlopen",
            "request",
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                self.assertNotIn(
                    node.func.id,
                    forbidden_names,
                    f"forbidden call {node.func.id}",
                )
            if isinstance(node.func, ast.Attribute):
                self.assertNotIn(
                    node.func.attr,
                    forbidden_attrs,
                    f"forbidden attr call {node.func.attr}",
                )

    def test_clamp_middle_value_is_deterministic_and_verified(self):
        reg = registry()
        provider = PythonPureProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-CLAMP",
            node_id="PY-1",
            specialist_id="python",
            operation_id="clamp_u64",
            inputs=(7, 3, 10),
        )
        result = SpecialistDispatcher(
            reg,
            {"python": provider},
        ).execute(request)
        self.assertEqual(7, result.result_value)
        self.assertEqual("u64", result.result_kind)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual("python.pure", result.provenance.source_id)
        self.assertEqual(
            "clamp_v_7_lo_3_hi_10",
            result.provenance.record_id,
        )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(1, provider.function_calls)

    def test_clamp_applies_low_and_high_bounds(self):
        reg = registry()
        provider = PythonPureProvider()
        dispatcher = SpecialistDispatcher(
            reg,
            {"python": provider},
        )
        low_req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-LOW",
            node_id="PY-L",
            specialist_id="python",
            operation_id="clamp_u64",
            inputs=(1, 3, 10),
        )
        high_req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-HIGH",
            node_id="PY-H",
            specialist_id="python",
            operation_id="clamp_u64",
            inputs=(99, 3, 10),
        )
        self.assertEqual(3, dispatcher.execute(low_req).result_value)
        self.assertEqual(10, dispatcher.execute(high_req).result_value)
        self.assertEqual(2, provider.function_calls)

    def test_clamp_low_above_high_fails_before_function(self):
        reg = registry()
        provider = PythonPureProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-BAD-RANGE",
            node_id="PY-BR",
            specialist_id="python",
            operation_id="clamp_u64",
            inputs=(7, 10, 3),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "low exceeds high",
        ):
            SpecialistDispatcher(
                reg,
                {"python": provider},
            ).execute(req)
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.function_calls)

    def test_clamp_bound_exceeded_fails_before_function(self):
        reg = registry()
        provider = PythonPureProvider()
        self.assertLess(PURE_U64_LIMIT, 1_000_001)
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-BOUND",
            node_id="PY-B",
            specialist_id="python",
            operation_id="clamp_u64",
            inputs=(1_000_001, 0, 1_000_001),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"python": provider},
            ).execute(req)
        self.assertEqual(0, provider.function_calls)

    def test_sort4_returns_canonical_sorted_token(self):
        reg = registry()
        provider = PythonPureProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-SORT",
            node_id="PY-S",
            specialist_id="python",
            operation_id="sort4_token",
            inputs=("sort4_9_2_7_4",),
        )
        res = SpecialistDispatcher(
            reg,
            {"python": provider},
        ).execute(req)
        self.assertEqual("sort4_2_4_7_9", res.result_value)
        self.assertEqual("token", res.result_kind)
        self.assertEqual("verified", res.verifier_status)
        self.assertEqual("sort4_9_2_7_4", res.provenance.record_id)
        self.assertEqual(1, provider.function_calls)

    def test_sort4_duplicate_values_are_stable(self):
        reg = registry()
        req_a = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-STABLE",
            node_id="PY-S2",
            specialist_id="python",
            operation_id="sort4_token",
            inputs=("sort4_4_1_4_1",),
        )
        req_b = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-STABLE",
            node_id="PY-S2",
            specialist_id="python",
            operation_id="sort4_token",
            inputs=("sort4_4_1_4_1",),
        )
        res_a = SpecialistDispatcher(
            reg,
            {"python": PythonPureProvider()},
        ).execute(req_a)
        res_b = SpecialistDispatcher(
            reg,
            {"python": PythonPureProvider()},
        ).execute(req_b)
        self.assertEqual("sort4_1_1_4_4", res_a.result_value)
        self.assertEqual(req_a.request_id, req_b.request_id)
        self.assertEqual(res_a.result_id, res_b.result_id)

    def test_sort4_malformed_fails_before_function(self):
        reg = registry()
        provider = PythonPureProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-MALFORMED",
            node_id="PY-M",
            specialist_id="python",
            operation_id="sort4_token",
            inputs=("sort_any_python_code",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "unsupported or malformed",
        ):
            SpecialistDispatcher(
                reg,
                {"python": provider},
            ).execute(req)
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.function_calls)

    def test_sort4_bound_exceeded_fails_before_function(self):
        reg = registry()
        provider = PythonPureProvider()
        self.assertLess(SORT4_LIMIT, 1_000_000)
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-SB",
            node_id="PY-SB",
            specialist_id="python",
            operation_id="sort4_token",
            inputs=("sort4_1000000_2_3_4",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"python": provider},
            ).execute(req)
        self.assertEqual(0, provider.function_calls)

    def test_unknown_operation_fails_before_provider_dispatch(self):
        reg = registry()
        provider = PythonPureProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-PY-X",
                node_id="PY-X",
                specialist_id="python",
                operation_id="eval_source",
                inputs=("sort4_9_2_7_4",),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.function_calls)

    def test_cancel_before_dispatch_has_zero_provider_and_function_calls(self):
        reg = registry()
        provider = PythonPureProvider()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-CANCEL",
            node_id="PY-C",
            specialist_id="python",
            operation_id="clamp_u64",
            inputs=(7, 3, 10),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"python": provider},
            ).execute(
                req,
                is_cancelled=lambda: True,
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.function_calls)

    def test_prior_specialists_remain_registered_and_memory_works(self):
        reg = registry()
        for key in (
            ("memory", "read_token"),
            ("mock", "echo_u64"),
            ("z3", "solve_sum2_token"),
            ("sympy", "simplify_eval_linear_token"),
            ("ortools", "solve_knap2_token"),
        ):
            self.assertIn(key, reg.by_key)
        memory = InMemoryMemoryProvider({"home": "Sapporo"})
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM-V19",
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

    def test_python_pure_provider_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        req = build_specialist_request(
            reg,
            correlation_request_id="REQ-PY-PLAN",
            node_id="PY-P",
            specialist_id="python",
            operation_id="sort4_token",
            inputs=("sort4_9_2_7_4",),
        )
        SpecialistDispatcher(
            reg,
            {"python": PythonPureProvider()},
        ).execute(req)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
