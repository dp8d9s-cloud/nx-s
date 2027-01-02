"""v2.17 hardening tests: i64 boundary discipline, call-depth
limits on every backend, JSON depth / lone-surrogate rejection.

Found by adversarial probing (Round 12): the shared VM keeps the
base CHA-X exact-arithmetic model (its HIR layer compiles its own
range checks), so NX-S enforces i64 discipline at its own layer:
literal range checks and wrapping constant folds in nxstack, and
matching guards in the JS / fast-JS / C backends.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxstack import compile_nxs_package, NxError
from nxc import transpile
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
import nxweb

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "spec", "chax_web_registry.json")
TOOLS = os.path.dirname(os.path.abspath(__file__))

REC = "s1 {n} cl1.1 ret fn1.1 dup 0 eq ?7 1 - cl1.1 ret 99 ret"


def run_vm(src):
    pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    return ChaXReferenceVm().execute_package_bytes(pkg).return_value


def run_c(src):
    c = transpile(with_checksum(src), runs=1)
    with tempfile.TemporaryDirectory() as d:
        exe = os.path.join(d, "p")
        open(os.path.join(d, "p.c"), "w").write(c)
        subprocess.run(["gcc", "-O2", "-fwrapv", "-o", exe,
                        os.path.join(d, "p.c"), "-lm"],
                       check=True, capture_output=True)
        r = subprocess.run([exe], capture_output=True, text=True,
                           timeout=30)
        return r.returncode, r.stdout.strip()


def run_js(cases):
    harness = os.path.join(TOOLS, "_v217_harness.mjs")
    with open(harness, "w") as f:
        f.write("""
import { runProgram } from "./nxs.mjs";
import { runFast } from "./nxfast.mjs";
const cases = JSON.parse(process.argv[2]);
const out = [];
for (const [name, src, fast] of cases) {
  try {
    const r = fast ? runFast(src) : runProgram(src, {});
    const v = r && r.s !== undefined ? r.s : r;
    out.push([name, "ok", typeof v === "number" && Number.isInteger(v)
      && !Number.isSafeInteger(v) ? BigInt(v).toString() : String(v)]);
  } catch (e) {
    out.push([name, e.constructor.name, String(e.message).slice(0, 40)]);
  }
}
console.log(JSON.stringify(out));
""")
    try:
        payload = [[name, with_checksum(src), fast]
                   for name, src, fast in cases]
        r = subprocess.run(["node", harness, json.dumps(payload)],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError("node harness failed: " + r.stderr[:300])
        return {name: (kind, val) for name, kind, val in json.loads(r.stdout)}
    finally:
        os.unlink(harness)


class TestVmJsonHardening(unittest.TestCase):
    def test_json_depth_200_traps_not_recursion_error(self):
        src = 's1 "' + "[" * 200 + "1" + "]" * 200 + '" jparse ret'
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)

    def test_json_depth_3000_traps(self):
        src = 's1 "' + "[" * 3000 + "1" + "]" * 3000 + '" jparse ret'
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)

    def test_json_depth_100_ok(self):
        src = 's1 "' + "[" * 100 + "1" + "]" * 100 + '" jparse ret'
        self.assertIsInstance(run_vm(src), list)

    def test_json_lone_surrogate_traps(self):
        src = 's1 "{\\"x\\": \\"\\\\ud800\\"}" jparse ret'
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)

    def test_json_int64_min_ok(self):
        self.assertEqual(run_vm('s1 "-9223372036854775808" jparse ret'),
                         -(1 << 63))

    def test_json_int64_overflow_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_vm('s1 "9223372036854775808" jparse ret')


class TestNxstackDiscipline(unittest.TestCase):
    def test_bare_2pow63_literal_rejected(self):
        with self.assertRaises(NxError):
            compile_nxs_package(with_checksum("s1 9223372036854775808 ret"),
                                registry_path=REG)

    def test_below_int64_min_rejected(self):
        with self.assertRaises(NxError):
            compile_nxs_package(with_checksum("s1 -9223372036854775809 ret"),
                                registry_path=REG)

    def test_int64_min_literal_compiles(self):
        self.assertEqual(run_vm("s1 -9223372036854775808 ret"), -(1 << 63))

    def test_folded_overflow_wraps_like_c(self):
        # MAX + 1 folds to INT64_MIN in both the VM package and C.
        self.assertEqual(run_vm("s1 9223372036854775807 1 + ret"),
                         -(1 << 63))
        code, out = run_c("s1 9223372036854775807 1 + ret")
        self.assertEqual((code, out), (0, str(-(1 << 63))))


class TestCallDepthParity(unittest.TestCase):
    def test_vm_depth_boundary(self):
        self.assertEqual(run_vm(REC.format(n=62)), 0)
        with self.assertRaises(ChaXVmTrap):
            run_vm(REC.format(n=63))

    def test_c_depth_boundary(self):
        self.assertEqual(run_c(REC.format(n=62)), (0, "0"))
        code, _ = run_c(REC.format(n=63))
        self.assertEqual(code, 3)

    def test_c_deep_recursion_traps_not_crashes(self):
        code, _ = run_c(REC.format(n=5000))
        self.assertEqual(code, 3)

    def test_js_depth_and_range_error(self):
        res = run_js([
            ("ok62", REC.format(n=62), False),
            ("trap63", REC.format(n=63), False),
            ("trap5000", REC.format(n=5000), False),
            ("fast_trap5000", REC.format(n=5000), True),
        ])
        self.assertEqual(res["ok62"], ("ok", "0"))
        self.assertEqual(res["trap63"][0], "Trap")
        self.assertEqual(res["trap5000"][0], "Trap")
        self.assertEqual(res["fast_trap5000"][0], "Trap")


class TestJsHardening(unittest.TestCase):
    def test_js_literal_range(self):
        res = run_js([
            ("big", "s1 9223372036854775808 ret", False),
            ("min", "s1 -9223372036854775808 ret", False),
            ("fast_big", "s1 9223372036854775808 ret", True),
            ("fast_float", "s1 1.5 2.25 f+ 0.25 f* ret", True),
        ])
        self.assertEqual(res["big"][0], "Trap")
        self.assertEqual(res["min"], ("ok", "-9223372036854775808"))
        self.assertEqual(res["fast_big"][0], "Trap")
        self.assertEqual(res["fast_float"], ("ok", "0.9375"))

    def test_js_json_hardening(self):
        res = run_js([
            ("deep", 's1 "' + "[" * 200 + "1" + "]" * 200 + '" jparse ret',
             False),
            ("surrogate", 's1 "{\\"x\\": \\"\\\\ud800\\"}" jparse ret', False),
            ("bigint", 's1 "9223372036854775808" jparse ret', False),
            ("minint", 's1 "-9223372036854775808" jparse ret', False),
        ])
        self.assertEqual(res["deep"][0], "Trap")
        self.assertEqual(res["surrogate"][0], "Trap")
        self.assertEqual(res["bigint"][0], "Trap")
        self.assertEqual(res["minint"], ("ok", "-9223372036854775808"))


class TestHostSafetyNet(unittest.TestCase):
    def test_surrogate_body_never_crashes_host(self):
        # jparse now traps on the surrogate, so the page program
        # traps; since Round 22 the host answers 400 with a short
        # sanitized reason (previously a generic 500). Either way
        # the host itself must not raise.
        from nxasm import assemble
        src = "s1 " + assemble(
            '"{\\"x\\": \\"\\\\ud800\\"}" jparse >2 <2 "x" mget >1 '
            'map "status" 200 set "body" <1 set '
            '"type" "text/plain" set ret')
        pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
        status, body, _ctype = nxweb.run_page(
            pkg, {"method": "GET", "path": "/", "query": {}})
        self.assertEqual(status, 400)
        self.assertTrue(body.startswith("bad request:"))
        self.assertNotIn("pc=", body)
        body.encode("utf-8")  # must not raise


if __name__ == "__main__":
    unittest.main()
