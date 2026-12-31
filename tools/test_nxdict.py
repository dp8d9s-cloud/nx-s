import unittest
from pathlib import Path

from chax_pl_compiler import IRInstruction, ProgramIR
from chax_pl_vm import CapabilityResult, ChaXReferenceVm
from nx import NxError, compile_nx, parse_nx, with_checksum
from nxdict import compile_nxd, compress_ir, parse_nxd

REGISTRY = Path(__file__).resolve().parents[1] / "spec" / "chax_v3_registry.json"


class MockAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return self.result


class NxDictTests(unittest.TestCase):
    def test_macro_expansion_matches_plain_nx(self):
        plain = with_checksum("x1;K0=7;K1=5;+2,0,1;R2")
        comp = with_checksum("x1;§2:0,7,1,5,2;R2")
        self.assertEqual(parse_nx(plain), parse_nxd(comp))
        result = ChaXReferenceVm().execute_bytes(compile_nxd(comp))
        self.assertEqual(12, result.return_value)

    def test_cap_verify_ret_macro_end_to_end(self):
        comp = with_checksum("x1;§0:0,1,22,0,0")
        code = compile_nxd(comp, registry_path=REGISTRY)
        adapter = MockAdapter(CapabilityResult(
            0, value="77", confidence=255, delta={"bat": "77"},
            namespace=1, action=0x16))
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_bytes(code)
        self.assertEqual("77", result.return_value.value)

    def test_ret_const_macro(self):
        result = ChaXReferenceVm().execute_bytes(compile_nxd(with_checksum("x1;§1:0,42")))
        self.assertEqual(42, result.return_value)

    def test_unknown_macro_structured_error(self):
        with self.assertRaises(NxError) as ctx:
            parse_nxd(with_checksum("x1;§9:1,2"))
        self.assertTrue(ctx.exception.fix)

    def test_wrong_param_count(self):
        with self.assertRaises(NxError):
            parse_nxd(with_checksum("x1;§1:0"))

    def test_compress_roundtrip(self):
        program = ProgramIR(6, (
            IRInstruction("U64_CONST", (0, 7)),
            IRInstruction("U64_CONST", (1, 5)),
            IRInstruction("I64_ADD", (2, 0, 1)),
            IRInstruction("CAP_CALL", (3, 1, 22, 0, 0)),
            IRInstruction("VERIFY", (3,)),
            IRInstruction("RET", (3,)),
        ))
        text = compress_ir(program)
        self.assertIn("§2:", text)
        self.assertIn("§0:", text)
        self.assertEqual(program.instructions, parse_nxd(text).instructions)


if __name__ == "__main__":
    unittest.main()
