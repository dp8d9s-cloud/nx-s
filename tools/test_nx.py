import unittest
from pathlib import Path

from chax_pl_vm import CapabilityResult, ChaXReferenceVm
from nx import NxError, compile_nx, decompile_ir, parse_nx, with_checksum

REGISTRY = Path(__file__).resolve().parents[1] / "spec" / "chax_v3_registry.json"


def nx(body: str) -> str:
    return with_checksum(body)


class MockAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return self.result


class NxTests(unittest.TestCase):
    def test_arithmetic_end_to_end(self):
        code = compile_nx(nx("x1;K0=7;K1=5;+2,0,1;K3=3;*2,2,3;R2"))
        result = ChaXReferenceVm().execute_bytes(code)
        self.assertEqual(36, result.return_value)

    def test_branch_end_to_end(self):
        body = "x1;K0=2;K1=3;<2,0,1;?2,6;K3=99;R3;K3=42;R3"
        result = ChaXReferenceVm().execute_bytes(compile_nx(nx(body)))
        self.assertEqual(42, result.return_value)

    def test_cap_call_end_to_end(self):
        # ns=1, action=0x16 (22) DEVICE_BASIC_STATE_READ, argc=0
        body = "x1;C0,1,22,0,0;R0"
        code = compile_nx(nx(body), registry_path=REGISTRY)
        adapter = MockAdapter(CapabilityResult(
            0, value="77", confidence=255, delta={"bat": "77"},
            namespace=1, action=0x16))
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_bytes(code)
        self.assertEqual([(1, 0x16, ())], adapter.calls)
        self.assertEqual("77", result.return_value.value)

    def test_cap_call_unknown_rejected_at_compile(self):
        with self.assertRaises(ValueError):
            compile_nx(nx("x1;C0,9,99,0,0;R0"), registry_path=REGISTRY)

    def test_checksum_mismatch_structured_error(self):
        good = nx("x1;K0=7;R0")
        bad = good[:-1] + ("0" if good[-1] != "0" else "1")
        with self.assertRaises(NxError) as ctx:
            parse_nx(bad)
        self.assertEqual(-1, ctx.exception.at)
        self.assertTrue(ctx.exception.fix)

    def test_unknown_symbol_structured_error(self):
        with self.assertRaises(NxError) as ctx:
            parse_nx(nx("x1;Z0,1"))
        self.assertEqual(0, ctx.exception.at)
        self.assertIn("operator", ctx.exception.expected)

    def test_operand_count_error(self):
        with self.assertRaises(NxError) as ctx:
            parse_nx(nx("x1;+2,0"))
        self.assertIn("3 operands", ctx.exception.expected)

    def test_leading_zero_rejected(self):
        with self.assertRaises(NxError):
            parse_nx(nx("x1;K0=07;R0"))

    def test_roundtrip_canonical(self):
        for body in (
            "x1;K0=7;K1=5;+2,0,1;R2",
            "x1;K0=2;K1=3;<2,0,1;?2,6;K3=99;R3;K3=42;R3",
            "x1;C0,1,22,0,0;V0;R0",
            "x1;K0=1;T9",
        ):
            text = nx(body)
            self.assertEqual(text, decompile_ir(parse_nx(text)))


if __name__ == "__main__":
    unittest.main()
