import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXText, ChaXVmTrap
import nxweb
from nxasm import assemble
from nxstdlib import STDLIB

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "spec", "chax_web_registry.json")

def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src), registry_path=REG)).return_value

def page(src):
    return compile_nxs_package(with_checksum(src), registry_path=REG)

class TestV27Ops(unittest.TestCase):
    def test_sort(self):
        self.assertEqual(run("s1 lst 5 psh 1 psh 4 psh 1 psh sort ret"),
                         [1, 1, 4, 5])
    def test_sort_type_trap(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 lst "x" txt psh sort ret')
    def test_split(self):
        self.assertEqual(run('s1 "a,b,c" "," split ret'),
                         [ChaXText("a"), ChaXText("b"), ChaXText("c")])
    def test_split_no_match(self):
        self.assertEqual(run('s1 "abc" "," split ret'), [ChaXText("abc")])
    def test_split_empty_sep_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run('s1 "abc" "" split ret')

class TestCaps(unittest.TestCase):
    def test_rand_range(self):
        pkg = page('s1 7 2 cap0 val 100 mod str txt >5 map >0 <0 "status" 200 set "body" <5 set <0 ret')
        status, body, _ = nxweb.run_page(pkg, {"method": "GET", "path": "/", "query": {}})
        self.assertEqual(status, 200)
        self.assertTrue(body.isdigit())
        self.assertTrue(0 <= int(body) < 100)
    def test_time_close(self):
        pkg = page('s1 7 3 cap0 val str txt >5 map >0 <0 "status" 200 set "body" <5 set <0 ret')
        status, body, _ = nxweb.run_page(pkg, {"method": "GET", "path": "/", "query": {}})
        self.assertEqual(status, 200)
        self.assertLess(abs(int(body) - int(time.time())), 10)

class TestAsmAndStdlib(unittest.TestCase):
    def test_assemble_labels(self):
        src = assemble("5 >0 @loop <0 0 eq ?@done <0 1 - >0 j@loop @done <0 ret")
        self.assertEqual(run("s1 " + src), 0)  # countdown reaches 0
    def test_stdlib_min_max_clamp(self):
        mod = "s1 7 3 cl10.2 ret " + " ".join(
            " ".join(items) for _n, items in STDLIB)
        self.assertEqual(run(mod), 3)
        mod = "s1 7 3 cl11.2 ret " + " ".join(
            " ".join(items) for _n, items in STDLIB)
        self.assertEqual(run(mod), 7)
        mod = "s1 15 0 10 cl12.3 ret " + " ".join(
            " ".join(items) for _n, items in STDLIB)
        self.assertEqual(run(mod), 10)
        mod = "s1 1 cl13.1 ret " + " ".join(
            " ".join(items) for _n, items in STDLIB)
        self.assertEqual(run(mod), 48271)

if __name__ == "__main__":
    unittest.main()
