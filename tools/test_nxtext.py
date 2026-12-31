import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
import nxweb

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "spec", "chax_web_registry.json")

def run_text(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(compile_nxs_package(with_checksum(src), registry_path=REG)).return_value

class TestTextOps(unittest.TestCase):
    def test_len(self):
        self.assertEqual(run_text('s1 "hello" tlen ret'), 5)
    def test_len_japanese(self):
        self.assertEqual(run_text('s1 "あいう" tlen ret'), 3)
    def test_char(self):
        self.assertEqual(run_text('s1 "A" 0 tchar ret'), 65)
    def test_char_out_of_range(self):
        with self.assertRaises(ChaXVmTrap):
            run_text('s1 "ab" 2 tchar ret')
    def test_slice(self):
        from chax_pl_vm import ChaXText
        self.assertEqual(run_text('s1 "hello" 1 3 tslice ret'), ChaXText("el"))
    def test_slice_bad_range(self):
        with self.assertRaises(ChaXVmTrap):
            run_text('s1 "ab" 0 3 tslice ret')
    def test_type_confusion_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_text("s1 42 tlen ret")

if __name__ == "__main__":
    unittest.main()
