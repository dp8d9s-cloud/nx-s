import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package, compile_nxs_module
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from nxasm import assemble

def run(src, asm=False):
    if asm:
        src = "s1 " + assemble(src)
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src))).return_value

def run_module(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    data = compile_nxs_module(with_checksum("s1 " + src))
    if isinstance(data, (bytes, bytearray)):
        return vm.execute_module_bytes(bytes(data)).return_value
    return vm.execute_module(data).return_value

class TestTSort(unittest.TestCase):
    def test_tsort(self):
        self.assertEqual(
            run('s1 lst "banana" psh "apple" psh "cherry" psh tsort ret'),
            ["apple", "banana", "cherry"])
    def test_tsort_mixed_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 lst "a" psh 1 psh tsort ret')

class TestSwitch(unittest.TestCase):
    def test_text_switch(self):
        src = ('<0 sw{ "/a" @x "/b" @y * @z } @x 1 ret @y 2 ret @z 3 ret')
        self.assertEqual(run(src.replace("<0", '"/a"'), asm=True), 1)
        self.assertEqual(run(src.replace("<0", '"/b"'), asm=True), 2)
        self.assertEqual(run(src.replace("<0", '"/q"'), asm=True), 3)
    def test_int_switch(self):
        src = '2 sw{ 1 2 2 4 * 6 } 10 ret 20 ret 30 ret'
        self.assertEqual(run("s1 " + src), 20)
    def test_switch_no_default_fallthrough(self):
        src = '9 sw{ 1 4 } 5 ret 10 ret'
        self.assertEqual(run("s1 " + src), 5)

class TestTry(unittest.TestCase):
    def test_catch_div_zero(self):
        src = ("try@h 10 0 / >0 endtry <0 ret "
               "@h drp 42 ret")
        self.assertEqual(run(src, asm=True), 42)
    def test_no_trap_path(self):
        src = "try@h 10 2 / >0 endtry <0 ret @h drp 42 ret"
        self.assertEqual(run(src, asm=True), 5)
    def test_trap_code_delivered(self):
        # handler entry stack: [code]; store it and return it
        src = "try@h 1 0 / ret @h >9 <9 ret"
        self.assertEqual(run(src, asm=True), 1)
    def test_uncaught_still_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run("s1 1 0 / ret")

class TestCallV(unittest.TestCase):
    def test_callv(self):
        src = ("5 f1 clv1 ret "
               "fn1.1 dup * ret")
        self.assertEqual(run_module(src), 25)
    def test_callv_computed(self):
        # fid chosen by arithmetic: 0 + 1 -> fn1
        src = ("7 0 1 + >9 <9 f9eq 0 0 eq + clv1 ret "
               "fn1.1 dup * ret")
        # simpler: push arg, push fid from register load
        src = "7 >8 1 >9 <8 <9 clv1 ret fn1.1 dup * ret"
        self.assertEqual(run_module(src), 49)
    def test_callv_bad_fid_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_module("5 f7 clv1 ret fn1.1 dup * ret")

if __name__ == "__main__":
    unittest.main()
