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
from chax_pl_verifier import (
    NUMERIC_LIMIT,
    VerifierJudgeProvider,
)
from generate_chax_pl_android_invocation_fixture import build_invocation_plan


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_specialist_registry.json"


def registry():
    return load_specialist_registry(REGISTRY)


class ChaXPlVerifierJudgeTests(unittest.TestCase):
    def test_registry_declares_verifier_as_pure(self):
        reg = registry()
        range_op = reg.by_key[
            ("verifier", "assert_range_token")
        ]
        judge_op = reg.by_key[
            ("verifier", "judge_min3_token")
        ]
        self.assertEqual("pure", range_op.authority)
        self.assertEqual("pure", judge_op.authority)
        self.assertEqual("token", range_op.inputs[0].kind)
        self.assertEqual("token", judge_op.inputs[0].kind)
        self.assertEqual("token", range_op.result_kind)
        self.assertEqual("token", judge_op.result_kind)

    def test_range_pass_returns_verified_result(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-RANGE",
            node_id="VER-1",
            specialist_id="verifier",
            operation_id="assert_range_token",
            inputs=("range_v_7_lo_3_hi_10",),
        )
        result = SpecialistDispatcher(
            reg,
            {"verifier": provider},
        ).execute(request)
        self.assertEqual("pass", result.result_value)
        self.assertEqual("verified", result.verifier_status)
        self.assertEqual(
            "verifier.local",
            result.provenance.source_id,
        )
        self.assertEqual(
            "verifier-v2.0",
            result.provenance.source_revision,
        )
        self.assertEqual(
            "range_v_7_lo_3_hi_10",
            result.provenance.record_id,
        )
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(1, provider.judge_calls)

    def test_range_fail_is_deterministic(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-RFAIL",
            node_id="VER-2",
            specialist_id="verifier",
            operation_id="assert_range_token",
            inputs=("range_v_12_lo_3_hi_10",),
        )
        result = SpecialistDispatcher(
            reg,
            {"verifier": provider},
        ).execute(request)
        self.assertEqual("fail", result.result_value)

    def test_invalid_range_fails_before_judge(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-RBAD",
            node_id="VER-RB",
            specialist_id="verifier",
            operation_id="assert_range_token",
            inputs=("range_v_7_lo_10_hi_3",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "low exceeds high",
        ):
            SpecialistDispatcher(
                reg,
                {"verifier": provider},
            ).execute(request)
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.judge_calls)

    def test_range_bound_exceeded_fails_before_judge(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        self.assertLess(NUMERIC_LIMIT, 1_000_001)
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-RBOUND",
            node_id="VER-RX",
            specialist_id="verifier",
            operation_id="assert_range_token",
            inputs=("range_v_1000001_lo_0_hi_1000001",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"verifier": provider},
            ).execute(request)
        self.assertEqual(0, provider.judge_calls)

    def test_judge_selects_lowest_eligible_score(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-JUDGE",
            node_id="VER-J1",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge3_s1_8_s2_3_s3_5_cap_10",),
        )
        result = SpecialistDispatcher(
            reg,
            {"verifier": provider},
        ).execute(request)
        self.assertEqual("winner_2", result.result_value)
        self.assertEqual(1, provider.judge_calls)

    def test_judge_tie_break_prefers_lowest_index(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-TIE",
            node_id="VER-J2",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge3_s1_4_s2_4_s3_9_cap_10",),
        )
        result = SpecialistDispatcher(
            reg,
            {"verifier": provider},
        ).execute(request)
        self.assertEqual("winner_1", result.result_value)

    def test_judge_rejects_when_all_exceed_cap(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-REJECT",
            node_id="VER-J3",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge3_s1_11_s2_12_s3_13_cap_10",),
        )
        result = SpecialistDispatcher(
            reg,
            {"verifier": provider},
        ).execute(request)
        self.assertEqual("reject", result.result_value)

    def test_malformed_judge_evidence_fails_before_judge(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-MAL",
            node_id="VER-M",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge_freeform_text",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "unsupported or malformed",
        ):
            SpecialistDispatcher(
                reg,
                {"verifier": provider},
            ).execute(request)
        self.assertEqual(1, provider.provider_calls)
        self.assertEqual(0, provider.judge_calls)

    def test_judge_bound_exceeded_fails_before_judge(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-JBOUND",
            node_id="VER-JB",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=(
                "judge3_s1_1000001_s2_2_s3_3_cap_10",
            ),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "bound exceeded",
        ):
            SpecialistDispatcher(
                reg,
                {"verifier": provider},
            ).execute(request)
        self.assertEqual(0, provider.judge_calls)

    def test_repeated_judgment_has_stable_ids(self):
        reg = registry()
        req_a = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-STABLE",
            node_id="VER-S",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge3_s1_8_s2_3_s3_5_cap_10",),
        )
        req_b = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-STABLE",
            node_id="VER-S",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge3_s1_8_s2_3_s3_5_cap_10",),
        )
        res_a = SpecialistDispatcher(
            reg,
            {"verifier": VerifierJudgeProvider()},
        ).execute(req_a)
        res_b = SpecialistDispatcher(
            reg,
            {"verifier": VerifierJudgeProvider()},
        ).execute(req_b)
        self.assertEqual(req_a.request_id, req_b.request_id)
        self.assertEqual(res_a.result_id, res_b.result_id)
        self.assertEqual(res_a.result_value, res_b.result_value)

    def test_unknown_operation_fails_before_provider_dispatch(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        with self.assertRaisesRegex(
            SpecialistValidationError,
            "unknown specialist operation",
        ):
            build_specialist_request(
                reg,
                correlation_request_id="REQ-V20-X",
                node_id="VER-X",
                specialist_id="verifier",
                operation_id="judge_freeform",
                inputs=("judge3_s1_1_s2_2_s3_3_cap_10",),
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.judge_calls)

    def test_cancel_before_dispatch_has_zero_calls(self):
        reg = registry()
        provider = VerifierJudgeProvider()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-CANCEL",
            node_id="VER-C",
            specialist_id="verifier",
            operation_id="assert_range_token",
            inputs=("range_v_7_lo_3_hi_10",),
        )
        with self.assertRaisesRegex(
            SpecialistExecutionError,
            "cancelled before dispatch",
        ):
            SpecialistDispatcher(
                reg,
                {"verifier": provider},
            ).execute(
                request,
                is_cancelled=lambda: True,
            )
        self.assertEqual(0, provider.provider_calls)
        self.assertEqual(0, provider.judge_calls)

    def test_prior_specialists_remain_registered(self):
        reg = registry()
        for key in (
            ("memory", "read_token"),
            ("mock", "echo_u64"),
            ("z3", "solve_sum2_token"),
            ("sympy", "simplify_eval_linear_token"),
            ("ortools", "solve_knap2_token"),
            ("python", "clamp_u64"),
            ("python", "sort4_token"),
        ):
            self.assertIn(key, reg.by_key)
        memory = InMemoryMemoryProvider({"home": "Sapporo"})
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-MEM-V20",
            node_id="MEM",
            specialist_id="memory",
            operation_id="read_token",
            inputs=("home",),
        )
        result = SpecialistDispatcher(
            reg,
            {"memory": memory},
        ).execute(request)
        self.assertEqual("Sapporo", result.result_value)

    def test_verifier_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        reg = registry()
        request = build_specialist_request(
            reg,
            correlation_request_id="REQ-V20-PLAN",
            node_id="VER-P",
            specialist_id="verifier",
            operation_id="judge_min3_token",
            inputs=("judge3_s1_8_s2_3_s3_5_cap_10",),
        )
        SpecialistDispatcher(
            reg,
            {"verifier": VerifierJudgeProvider()},
        ).execute(request)
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
