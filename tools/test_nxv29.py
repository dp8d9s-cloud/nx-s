import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXText, ChaXVmTrap
from nxc import transpile

def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src))).return_value

def run_c(src):
    c = transpile(with_checksum(src))
    with tempfile.TemporaryDirectory() as d:
        p, e = os.path.join(d, "p.c"), os.path.join(d, "p")
        open(p, "w").write(c)
        subprocess.run(["gcc", "-O2", "-fwrapv", "-o", e, p, "-lm"],
                       check=True, capture_output=True)
        r = subprocess.run([e], capture_output=True, text=True)
        return r.stdout.strip()

class TestFloats(unittest.TestCase):
    def test_arith(self):
        self.assertEqual(run("s1 1.5 2.25 f+ fstr ret"), "3.75")
        self.assertEqual(run("s1 10.0 4.0 f/ fstr ret"), "2.5")
        self.assertEqual(run("s1 0.1 0.2 f+ fstr ret"), "0.3")
        self.assertEqual(run("s1 2.0 3.0 f* 1.5 f- fstr ret"), "4.5")
    def test_convert(self):
        self.assertEqual(run("s1 7 i2f 2.0 f/ fstr ret"), "3.5")
        self.assertEqual(run("s1 3.99 f2i ret"), 3)
        self.assertEqual(run("s1 -3.99 f2i ret"), -3)
    def test_compare_sqrt(self):
        self.assertEqual(run("s1 1.5 2.5 flt ret"), 1)
        self.assertEqual(run("s1 2.0 2.0 feq ret"), 1)
        self.assertEqual(run("s1 2.25 fsqrt fstr ret"), "1.5")
    def test_traps(self):
        for src in ("s1 1.0 0.0 f/ ret", "s1 -1.0 fsqrt ret",
                    "s1 1 2.0 f+ ret", "s1 1.0 2 + ret",
                    "s1 1.0e0 fstr ret"):
            with self.assertRaises(Exception, msg=src):
                run(src)
    def test_c_parity(self):
        self.assertEqual(run_c("s1 1.5 2.25 f+ ret"), "3.75")
        self.assertEqual(run_c("s1 10.0 4.0 f/ ret"), "2.5")
        self.assertEqual(run_c("s1 7 i2f 2.0 f/ ret"), "3.5")
        self.assertEqual(run_c("s1 2.25 fsqrt ret"), "1.5")
        self.assertEqual(run_c("s1 3.99 f2i ret"), "3")

if __name__ == "__main__":
    unittest.main()
