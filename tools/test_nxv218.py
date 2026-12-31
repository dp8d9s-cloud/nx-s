"""v2.18 LIST_SET tests across VM / JS / C."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxasm import assemble
from nxstack import compile_nxs_package
from nxc import transpile
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap


def asm(src):
    body = src[3:] if src.startswith("s1 ") else src
    return "s1 " + assemble(body)

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "spec", "chax_web_registry.json")
TOOLS = os.path.dirname(os.path.abspath(__file__))

FILL = ("s1 lst >0 0 >1 @loop <1 5 lt ?@body j@end "
        "@body <0 0 psh drp <1 1 + >1 j@loop "
        "@end 0 >1 @fill <1 5 lt ?@fb j@sum "
        "@fb <0 <1 <1 10 * lset drp <1 1 + >1 j@fill "
        "@sum 0 >2 0 >1 @sl <1 5 lt ?@sb j@done "
        "@sb <2 <0 <1 get + >2 <1 1 + >1 j@sl "
        "@done <2 ret")


def run_vm(src):
    pkg = compile_nxs_package(with_checksum(asm(src)), registry_path=REG)
    return ChaXReferenceVm().execute_package_bytes(pkg).return_value


def run_c(src):
    c = transpile(with_checksum(asm(src)), runs=1)
    with tempfile.TemporaryDirectory() as d:
        exe = os.path.join(d, "p")
        open(os.path.join(d, "p.c"), "w").write(c)
        subprocess.run(["gcc", "-O2", "-fwrapv", "-o", exe,
                        os.path.join(d, "p.c"), "-lm"],
                       check=True, capture_output=True)
        r = subprocess.run([exe], capture_output=True, text=True,
                           timeout=30)
        return r.returncode, r.stdout.strip()


def run_js(src):
    harness = os.path.join(TOOLS, "_v218_harness.mjs")
    with open(harness, "w") as f:
        f.write("""
import { runProgram } from "./nxs.mjs";
try {
  const r = runProgram(process.argv[2], {});
  console.log(JSON.stringify(["ok", String(r)]));
} catch (e) {
  console.log(JSON.stringify([e.constructor.name, String(e.message)]));
}
""")
    try:
        r = subprocess.run(["node", harness, with_checksum(asm(src))],
                           capture_output=True, text=True, timeout=30)
        return tuple(json.loads(r.stdout))
    finally:
        os.unlink(harness)


class TestListSet(unittest.TestCase):
    def test_fill_and_sum_vm(self):
        self.assertEqual(run_vm(FILL), 0 + 10 + 20 + 30 + 40)

    def test_fill_and_sum_c(self):
        self.assertEqual(run_c(FILL), (0, "100"))

    def test_fill_and_sum_js(self):
        self.assertEqual(run_js(FILL), ("ok", "100"))

    def test_out_of_range_traps(self):
        src = "s1 lst 7 psh 5 9 lset ret"
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_c(src)[0], 3)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_negative_index_traps(self):
        src = "s1 lst 7 psh -1 9 lset ret"
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)

    def test_alias_sees_mutation(self):
        # MOV copies the reference: writing via one name is visible
        # through the other (same rule as LIST_PUSH).
        src = "s1 lst 1 psh 2 psh >0 <0 >1 <1 0 99 lset drp <0 0 get ret"
        self.assertEqual(run_vm(src), 99)
        self.assertEqual(run_js(src), ("ok", "99"))

    def test_text_elements(self):
        src = 's1 lst "a" psh "b" psh >0 <0 1 "z" lset drp <0 1 get ret'
        self.assertEqual(str(run_vm(src)), "z")
        self.assertEqual(run_c(src), (0, "z"))


if __name__ == "__main__":
    unittest.main()
