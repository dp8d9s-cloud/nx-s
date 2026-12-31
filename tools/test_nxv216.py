import subprocess, sys, tempfile, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unittest
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from test_nxc import run_c

def run_vm(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src))).return_value

def run_js(src):
    harness = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "_tmp_v216.mjs")
    with open(harness, "w") as f:
        f.write('import { runProgram } from "./nxs.mjs";\n'
                f'const r = runProgram({src!r});\n'
                'console.log(r instanceof Object && r.s !== undefined ? r.s : r);\n')
    try:
        out = subprocess.run(["node", harness], capture_output=True, text=True)
        return out.stdout.strip(), out.returncode
    finally:
        os.unlink(harness)

class TestBuilder(unittest.TestCase):
    SRC = 's1 bnew "hello" badd " " badd "world" badd bfin ret'

    def test_vm(self):
        self.assertEqual(run_vm(self.SRC), "hello world")

    def test_js(self):
        out, rc = run_js(with_checksum(self.SRC))
        self.assertEqual((out, rc), ("hello world", 0))

    def test_c(self):
        self.assertEqual(run_c(self.SRC).stdout.strip(), "hello world")

    def test_c_builder_return_prints(self):
        self.assertEqual(run_c('s1 bnew "abc" badd ret').stdout.strip(), "abc")

    def test_add_on_list_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_vm('s1 lst "x" badd ret')

    def test_finish_on_text_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_vm('s1 "x" bfin ret')

    def test_finish_cap_traps(self):
        chunk = "x" * 200
        src = ('s1 bnew >0 0 >1 @l <1 200 lt ?@b j@e @b <0 "'
               + chunk + '" badd >0 <1 1 + >1 j@l @e <0 bfin ret')
        from nxasm import assemble
        with self.assertRaises(ChaXVmTrap):
            run_vm("s1 " + assemble(src[3:]))

if __name__ == "__main__":
    unittest.main()
