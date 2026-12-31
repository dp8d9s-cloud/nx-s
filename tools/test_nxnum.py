import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap

def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(compile_nxs_package(with_checksum(src))).return_value

class TestNum(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(run('s1 "42" num ret'), 42)
    def test_parse_zero(self):
        self.assertEqual(run('s1 "0" num ret'), 0)
    def test_alpha_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 "4x" num ret')
    def test_empty_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 "" num ret')
    def test_negative_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 "-3" num ret')
    def test_overflow_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 "9999999999999999999" num ret')

if __name__ == "__main__":
    unittest.main()
