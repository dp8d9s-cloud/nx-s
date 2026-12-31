import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap

def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_bytes(compile_nxs(with_checksum(src))).return_value

class TestMod(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(run("s1 17 5 mod ret"), 2)
    def test_negative_lhs(self):
        self.assertEqual(run("s1 0 17 - 5 mod ret"), -2)
    def test_zero_rhs_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run("s1 17 0 mod ret")
    def test_exact(self):
        self.assertEqual(run("s1 20 5 mod ret"), 0)

if __name__ == "__main__":
    unittest.main()
