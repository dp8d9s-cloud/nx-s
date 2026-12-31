import unittest
from pathlib import Path

from chax_pl_vm import CapabilityResult, ChaXReferenceVm
from nx import NxError, with_checksum
from nxstack import compile_nxs

REGISTRY = Path(__file__).resolve().parents[1] / "spec" / "chax_v3_registry.json"


class MockAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return self.result


def run(text, adapter=None):
    if adapter is None:
        vm = ChaXReferenceVm()
        return vm.execute_bytes(compile_nxs(text)).return_value
    vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
    return vm.execute_bytes(compile_nxs(text, registry_path=REGISTRY)).return_value


class NxStackTests(unittest.TestCase):
    def test_arith(self):
        self.assertEqual(36, run(with_checksum("s1 7 5 + 3 * ret")))

    def test_cap(self):
        adapter = MockAdapter(CapabilityResult(
            0, value="77", confidence=255, delta={"bat": "77"},
            namespace=1, action=0x16))
        result = run(with_checksum("s1 1 22 cap0 ver ret"), adapter)
        self.assertEqual("77", result.value)
        self.assertEqual([(1, 22, ())], adapter.calls)

    def test_branch(self):
        adapter = MockAdapter(CapabilityResult(
            0, value="77", confidence=255, delta={}, namespace=1, action=0x16))
        result = run(with_checksum("s1 7 5 + 12 eq ?7 trp1 1 22 cap0 ret"), adapter)
        self.assertEqual("77", result.value)

    def test_loop_with_named_regs(self):
        # total in r0, i in r1. Items:
        # 0:'0' 1:'>0' 2:'5' 3:'>1' 4:'<1' 5:'?8' 6:'<0' 7:'ret'
        # 8:'<0' 9:'<1' 10:'+' 11:'>0' 12:'<1' 13:'1' 14:'-' 15:'>1' 16:'j4'
        text = with_checksum(
            "s1 0 >0 5 >1 <1 ?8 <0 ret <0 <1 + >0 <1 1 - >1 j4")
        self.assertEqual(15, run(text))

    def test_depth_mismatch_rejected(self):
        with self.assertRaises(NxError):
            compile_nxs(with_checksum("s1 7 ?0 ret"))

    def test_unknown_item(self):
        with self.assertRaises(NxError):
            compile_nxs(with_checksum("s1 7 frobnicate ret"))


if __name__ == "__main__":
    unittest.main()
