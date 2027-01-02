"""v2.21 FOLD / LIST_SUM tests across VM / JS / nxsa (+ C rejection)."""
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
from nxstdlib import STDLIB_BY_ID, STDLIB_NAMES
from nxc import transpile, NxError
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "spec", "chax_web_registry.json")
TOOLS = os.path.dirname(os.path.abspath(__file__))

ADD = " ".join(STDLIB_BY_ID[17])
MUL = " ".join(STDLIB_BY_ID[18])
JSON_OBJ = '"{\\"a\\":10,\\"b\\":20,\\"c\\":30}"'


def run_vm(src, **kw):
    pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    return ChaXReferenceVm(**kw).execute_package_bytes(pkg).return_value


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


def run_vm_asm(body, **kw):
    return run_vm(with_checksum_body(body), **kw)


def with_checksum_body(body):
    return "s1 " + assemble(body)


def _run_js_module(module, src, is_async):
    harness = os.path.join(TOOLS, "_v221_harness.mjs")
    call = (f"await runProgramAsync(process.argv[2], {{}})"
            if is_async else "runProgram(process.argv[2], {})")
    imp = ("runProgramAsync" if is_async else "runProgram")
    with open(harness, "w") as f:
        f.write(f"""
import {{ {imp} }} from "./{module}";
function norm(v) {{
  if (Array.isArray(v)) return v.map(norm);
  if (v && typeof v === "object" && typeof v.s === "string") return v.s;
  return v;
}}
try {{
  const r = {call};
  console.log(JSON.stringify(["ok", norm(r)]));
}} catch (e) {{
  console.log(JSON.stringify([e.constructor.name, String(e.message)]));
}}
""")
    try:
        r = subprocess.run(["node", harness, with_checksum(src)],
                           capture_output=True, text=True, timeout=30)
        return tuple(json.loads(r.stdout))
    finally:
        os.unlink(harness)


def run_js(src):
    return _run_js_module("nxs.mjs", src, False)


def run_jsa(src):
    return _run_js_module("nxsa.mjs", src, True)


def run_js_asm(body):
    return run_js(with_checksum_body(body))


def plain(v):
    if isinstance(v, list):
        return [plain(x) for x in v]
    return str(v) if type(v).__name__ == "ChaXText" else v


class TestListSum(unittest.TestCase):
    def test_sum_t4_shape(self):
        src = f"s1 {JSON_OBJ} jparse mvals sum ret"
        self.assertEqual(run_vm(src), 60)
        self.assertEqual(run_js(src), ("ok", 60))
        self.assertEqual(run_jsa(src), ("ok", 60))

    def test_sum_built_list(self):
        src = "s1 lst 5 psh 7 psh 8 psh sum ret"
        self.assertEqual(run_vm(src), 20)
        self.assertEqual(run_js(src), ("ok", 20))

    def test_sum_returns_int(self):
        self.assertIsInstance(run_vm("s1 lst 1 psh 2 psh sum ret"), int)

    def test_sum_empty_is_zero(self):
        self.assertEqual(run_vm("s1 lst sum ret"), 0)
        self.assertEqual(run_js("s1 lst sum ret"), ("ok", 0))

    def test_sum_non_list_traps(self):
        for src in ("s1 5 sum ret", "s1 map sum ret"):
            with self.assertRaises(ChaXVmTrap):
                run_vm(src)
            self.assertEqual(run_js(src)[0], "Trap")

    def test_sum_mixed_types_trap(self):
        for src in ('s1 lst 1 psh "x" psh sum ret',
                    "s1 lst 1 psh 1.5 psh sum ret"):
            with self.assertRaises(ChaXVmTrap):
                run_vm(src)
            self.assertEqual(run_js(src)[0], "Trap")

    def test_sum_max_size_list(self):
        # 4096 elements (the list cap): sum 1..4096 = 4096*4097/2.
        body = ("lst >0 1 >1 @l <1 4096 le ?@b j@e "
                "@b <0 <1 psh drp <1 1 + >1 j@l @e <0 sum ret")
        self.assertEqual(run_vm_asm(body, max_steps=10 ** 6), 8390656)
        self.assertEqual(run_js_asm(body), ("ok", 8390656))


class TestFold(unittest.TestCase):
    def test_fold_add_t4_shape(self):
        src = f"s1 {JSON_OBJ} jparse mvals 0 f17 fold ret " + ADD
        self.assertEqual(run_vm(src), 60)
        self.assertEqual(run_js(src), ("ok", 60))
        self.assertEqual(run_jsa(src), ("ok", 60))

    def test_fold_mul(self):
        src = "s1 lst 3 psh 4 psh 5 psh 1 f18 fold ret " + MUL
        self.assertEqual(run_vm(src), 60)
        self.assertEqual(run_js(src), ("ok", 60))

    def test_fold_empty_returns_init(self):
        src = "s1 lst 42 f17 fold ret " + ADD
        self.assertEqual(run_vm(src), 42)
        self.assertEqual(run_js(src), ("ok", 42))

    def test_fold_custom_function(self):
        # fn30(acc, elem) = acc*10 + elem: folds [1,2,3] to 123.
        # (callee stack is [acc, elem]; >7 takes elem, >6 takes acc)
        src = ("s1 lst 1 psh 2 psh 3 psh 0 f30 fold ret "
               "fn30.2 >7 >6 <6 10 * <7 + ret")
        self.assertEqual(run_vm(src), 123)
        self.assertEqual(run_js(src), ("ok", 123))

    def test_fold_does_not_consume_list(self):
        src = "s1 lst 1 psh 2 psh 3 psh >0 <0 0 f17 fold <0 len + ret " + ADD
        self.assertEqual(run_vm(src), 9)
        self.assertEqual(run_js(src), ("ok", 9))

    def test_fold_float_accumulator(self):
        src = ("s1 lst 1.5 psh 2.5 psh 2.0 psh 0.0 f21 fold ret "
               "fn21.2 f+ ret")
        self.assertAlmostEqual(run_vm(src), 6.0)
        self.assertAlmostEqual(run_js(src)[1], 6.0)

    def test_fold_non_list_traps(self):
        src = "s1 5 0 f17 fold ret " + ADD
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_fold_unknown_fid_traps(self):
        src = "s1 lst 1 psh 0 f99 fold ret"
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_fold_wrong_argc_traps(self):
        # fn13 (prng) takes 1 argument, not 2.
        src = ("s1 lst 1 psh 0 f13 fold ret " + " ".join(STDLIB_BY_ID[13]))
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_fold_trapping_callee_propagates(self):
        src = ("s1 lst 1 psh 2 psh 0 f20 fold ret "
               "fn20.2 + 1 0 / ret")
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_fold_trap_caught_by_caller_try(self):
        main = assemble("try@h lst 1 psh 2 psh 0 f20 fold >0 endtry "
                        "<0 ret @h drp 777 ret")
        src = "s1 " + main + " fn20.2 + 1 0 / ret"
        self.assertEqual(run_vm(src), 777)
        self.assertEqual(run_js(src), ("ok", 777))

    def test_fold_max_size_list(self):
        main = assemble("lst >0 1 >1 @l <1 4096 le ?@b j@e "
                        "@b <0 <1 psh drp <1 1 + >1 j@l @e <0 0 f17 fold ret")
        src = "s1 " + main + " " + ADD
        self.assertEqual(run_vm(src, max_steps=10 ** 6), 8390656)
        self.assertEqual(run_js(src), ("ok", 8390656))

    def test_fold_step_budget_bounds(self):
        # The shared step budget must stop a fold mid-flight (the list
        # build fits in 12 steps; the per-element calls do not).
        src = "s1 lst 1 psh 2 psh 3 psh 0 f17 fold ret " + ADD
        with self.assertRaises(ChaXVmTrap):
            run_vm(src, max_steps=12)


class TestBackendsAndStdlib(unittest.TestCase):
    def test_c_backend_matches(self):
        # Round 23: the C AOT covers LIST_SUM and FOLD (through the
        # indirect-call dispatcher); results match the VM.
        self.assertEqual(run_c("s1 lst 1 psh 2 psh sum ret"), "3")
        self.assertEqual(
            run_c("s1 lst 1 psh 2 psh 0 f17 fold ret " + ADD), "3")
        # JSON and try remain rejected by the C AOT.
        with self.assertRaises(NxError):
            transpile(with_checksum('s1 "{}" jparse ret'))

    def test_stdlib_registration(self):
        self.assertEqual(STDLIB_NAMES["add"], (17, 2))
        self.assertEqual(STDLIB_NAMES["mul"], (18, 2))
        self.assertIn(17, STDLIB_BY_ID)
        self.assertIn(18, STDLIB_BY_ID)


if __name__ == "__main__":
    unittest.main()
