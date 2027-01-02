"""v2.20 MAP_VALUES / MAP_KEYS tests across VM / JS / C.
(The C backend rejected these until Round 23; it now matches.)"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxstack import compile_nxs_package
from nxc import transpile, NxError
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "spec", "chax_web_registry.json")
TOOLS = os.path.dirname(os.path.abspath(__file__))


def run_vm(src):
    pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    return ChaXReferenceVm().execute_package_bytes(pkg).return_value


def run_c(src):
    c = transpile(with_checksum(src))
    with tempfile.TemporaryDirectory() as d:
        cpath, exe = os.path.join(d, "p.c"), os.path.join(d, "p")
        open(cpath, "w").write(c)
        subprocess.run(["gcc", "-O2", "-fwrapv", "-o", exe, cpath, "-lm"],
                       check=True, capture_output=True)
        r = subprocess.run([exe], capture_output=True, text=True,
                           timeout=20)
        assert r.returncode == 0, (src, r.stderr)
        return r.stdout.strip()


def run_js(src):
    harness = os.path.join(TOOLS, "_v220_harness.mjs")
    with open(harness, "w") as f:
        f.write("""
import { runProgram } from "./nxs.mjs";
function norm(v) {
  if (Array.isArray(v)) return v.map(norm);
  if (v && typeof v === "object" && typeof v.s === "string") return v.s;
  return v;
}
try {
  const r = runProgram(process.argv[2], {});
  console.log(JSON.stringify(["ok", norm(r)]));
} catch (e) {
  console.log(JSON.stringify([e.constructor.name, String(e.message)]));
}
""")
    try:
        r = subprocess.run(["node", harness, with_checksum(src)],
                           capture_output=True, text=True, timeout=30)
        return tuple(json.loads(r.stdout))
    finally:
        os.unlink(harness)


def plain(v):
    if isinstance(v, list):
        return [plain(x) for x in v]
    return str(v) if hasattr(v, "s") or type(v).__name__ == "ChaXText" else v


BUILD = 's1 map >0 <0 "a" 10 set "b" 20 set "c" 30 set'


class TestMapBulk(unittest.TestCase):
    def test_values_insertion_order_vm(self):
        self.assertEqual(plain(run_vm(BUILD + " mvals ret")), [10, 20, 30])

    def test_values_insertion_order_js(self):
        self.assertEqual(run_js(BUILD + " mvals ret"), ("ok", [10, 20, 30]))

    def test_keys_insertion_order_vm(self):
        self.assertEqual(plain(run_vm(BUILD + " mkeys ret")), ["a", "b", "c"])

    def test_keys_insertion_order_js(self):
        self.assertEqual(run_js(BUILD + " mkeys ret"), ("ok", ["a", "b", "c"]))

    def test_values_sum(self):
        src = (BUILD + " mvals >1 <1 0 get <1 1 get + <1 2 get + ret")
        self.assertEqual(run_vm(src), 60)
        self.assertEqual(run_js(src), ("ok", 60))

    def test_empty_map(self):
        self.assertEqual(plain(run_vm("s1 map mvals len ret")), 0)
        self.assertEqual(run_vm("s1 map mkeys len ret"), 0)
        self.assertEqual(run_js("s1 map mvals len ret"), ("ok", 0))

    def test_non_map_traps(self):
        for src in ("s1 lst mvals ret", "s1 5 mkeys ret"):
            with self.assertRaises(ChaXVmTrap):
                run_vm(src)
            self.assertEqual(run_js(src)[0], "Trap")

    def test_int_keys_keep_type(self):
        src = 's1 map >0 <0 7 70 set 8 80 set mkeys ret'
        self.assertEqual(plain(run_vm(src)), [7, 8])
        self.assertEqual(run_js(src), ("ok", [7, 8]))

    def test_result_list_is_fresh(self):
        # Mutating the returned list must not grow the map.
        src = BUILD + " mvals 99 psh drp <0 mlen ret"
        self.assertEqual(run_vm(src), 3)
        self.assertEqual(run_js(src), ("ok", 3))

    def test_elements_are_references(self):
        # A list stored as a value comes back as the same object.
        src = ('s1 map >0 lst 5 psh >1 <0 "x" <1 set '
               '<0 mvals 0 get 0 get ret')
        self.assertEqual(run_vm(src), 5)
        self.assertEqual(run_js(src), ("ok", 5))

    def test_overwrite_keeps_first_position(self):
        src = BUILD + ' "a" 99 set mvals ret'
        self.assertEqual(plain(run_vm(src)), [99, 20, 30])
        self.assertEqual(run_js(src), ("ok", [99, 20, 30]))

    def test_jparse_object_bulk(self):
        # The T4 shape: parse JSON, take all values at once.
        src = ('s1 "{\\"p\\":3,\\"q\\":4,\\"r\\":5}" jparse mvals >1 '
               "<1 0 get <1 1 get + <1 2 get + ret")
        self.assertEqual(run_vm(src), 12)
        self.assertEqual(run_js(src), ("ok", 12))

    def test_c_backend_matches(self):
        # Round 23: the C AOT covers MAP_VALUES / MAP_KEYS; an int
        # list prints comma-joined, matching the VM's values.
        self.assertEqual(run_c(BUILD + " mvals ret"), "10,20,30")
        self.assertEqual(run_c(BUILD + " mvals sum ret"), "60")
        self.assertEqual(run_c(BUILD + " mkeys len ret"), "3")


if __name__ == "__main__":
    unittest.main()
