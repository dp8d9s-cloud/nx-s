import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from nxc import transpile

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "spec", "chax_web_registry.json")

def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src), registry_path=REG)).return_value

def run_c(src):
    c = transpile(with_checksum(src))
    with tempfile.TemporaryDirectory() as d:
        p, e = os.path.join(d, "p.c"), os.path.join(d, "p")
        open(p, "w").write(c)
        subprocess.run(["gcc", "-O2", "-fwrapv", "-o", e, p], check=True, capture_output=True)
        r = subprocess.run([e], capture_output=True, text=True)
        return r.stdout.strip()

class TestV28(unittest.TestCase):
    def test_compare_logic(self):
        self.assertEqual(run("s1 3 5 ne ret"), 1)
        self.assertEqual(run("s1 5 5 le ret"), 1)
        self.assertEqual(run("s1 0 not ret"), 1)
        self.assertEqual(run("s1 7 not ret"), 0)
    def test_bitwise(self):
        self.assertEqual(run("s1 12 10 band ret"), 8)
        self.assertEqual(run("s1 12 10 bor ret"), 14)
        self.assertEqual(run("s1 12 10 bxor ret"), 6)
        self.assertEqual(run("s1 3 4 shl ret"), 48)
        self.assertEqual(run("s1 48 4 shr ret"), 3)
        self.assertEqual(run("s1 -16 2 shr ret"), -4)
    def test_shift_trap(self):
        with self.assertRaises(ChaXVmTrap):
            run("s1 1 64 shl ret")
    def test_find(self):
        self.assertEqual(run('s1 "hello world" "wor" find ret'), 6)
        self.assertEqual(run('s1 "あいうえお" "う" find ret'), 2)
        self.assertEqual(run('s1 "abc" "z" find ret'), -1)
    def test_pop_rev(self):
        self.assertEqual(run("s1 lst 1 psh 2 psh 3 psh pop ret"), 3)
        self.assertEqual(run("s1 lst 1 psh 2 psh 3 psh rev ret"), [3, 2, 1])
        with self.assertRaises(ChaXVmTrap):
            run("s1 lst pop ret")
    def test_map_len_del(self):
        self.assertEqual(run('s1 map >0 <0 "a" 1 set "b" 2 set mlen ret'), 2)
        self.assertEqual(run('s1 map >0 <0 "a" 1 set "b" 2 set "a" mdel mlen ret'), 1)
        with self.assertRaises(ChaXVmTrap):
            run('s1 map >0 <0 "a" mdel ret')
    def test_c_parity(self):
        self.assertEqual(run_c("s1 12 10 bxor 3 shl ret"), "48")
        self.assertEqual(run_c('s1 "hello" "ll" find ret'), "2")
        self.assertEqual(run_c("s1 lst 1 psh 2 psh 3 psh pop ret"), "3")
        self.assertEqual(run_c("s1 lst 1 psh 2 psh rev ret"), "2,1")

if __name__ == "__main__":
    unittest.main()
