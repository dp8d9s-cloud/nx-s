"""Round 22 (small details): JS comparison ops aligned with the VM,
stdlib fn21 isqrt / fn22 sign, and the grammar's v2.20 / v2.21
worked examples (kept verified by this file).

Round 22 item 1: the reference VM's I64_EQ / I64_LT / I64_NE /
I64_LE require int operands (_require_int) and trap on TEXT, list
or map operands. nxs.mjs used JS === / <, which silently compared
objects instead (a TEXT eq returned 0). Both JS runtimes now trap
on any non-number operand; numbers behave exactly as before (the
int/float separation trap remains un-reproducible in JS — the
documented asymmetry). nxfast's numeric-only loop is unchanged:
its values are numbers by construction.
"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxasm import assemble
from nxstack import compile_nxs_package
from nxstdlib import STDLIB_BY_ID, STDLIB_NAMES
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "spec", "chax_web_registry.json")
TOOLS = os.path.dirname(os.path.abspath(__file__))

ISQRT = " ".join(STDLIB_BY_ID[21])
SIGN = " ".join(STDLIB_BY_ID[22])
ADD = " ".join(STDLIB_BY_ID[17])


def run_vm(src, **kw):
    pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    return ChaXReferenceVm(**kw).execute_package_bytes(pkg).return_value


def _run_js_module(module, fn, src):
    harness = os.path.join(TOOLS, "_r22_harness.mjs")
    with open(harness, "w") as f:
        f.write(f"""
import {{ {fn} }} from "./{module}";
function norm(v) {{
  if (Array.isArray(v)) return v.map(norm);
  if (v && typeof v === "object" && typeof v.s === "string") return v.s;
  return v;
}}
try {{
  const r = {fn}(process.argv[2]);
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
    return _run_js_module("nxs.mjs", "runProgram", src)


def run_fast(src):
    return _run_js_module("nxfast.mjs", "runFast", src)


def plain(v):
    if type(v).__name__ == "ChaXText":
        return str(v)
    if isinstance(v, list):
        return [plain(x) for x in v]
    return v


class TestComparisonParity(unittest.TestCase):
    def assert_traps_everywhere(self, src):
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_text_eq_traps(self):
        self.assert_traps_everywhere('s1 "a" "a" eq ret')

    def test_text_lt_traps(self):
        self.assert_traps_everywhere('s1 "a" "b" lt ret')

    def test_text_ne_le_trap(self):
        self.assert_traps_everywhere('s1 "a" "b" ne ret')
        self.assert_traps_everywhere('s1 "a" "b" le ret')

    def test_list_eq_lt_trap(self):
        self.assert_traps_everywhere("s1 lst 1 psh lst eq ret")
        self.assert_traps_everywhere("s1 lst 1 psh lst lt ret")

    def test_map_eq_traps(self):
        self.assert_traps_everywhere('s1 map "a" 1 set map eq ret')

    def test_mixed_text_int_traps(self):
        self.assert_traps_everywhere('s1 "a" 1 eq ret')
        self.assert_traps_everywhere('s1 1 "a" lt ret')

    def test_numeric_comparisons_unchanged(self):
        for src, want in [("s1 3 3 eq ret", 1), ("s1 3 4 eq ret", 0),
                          ("s1 3 4 lt ret", 1), ("s1 4 3 lt ret", 0),
                          ("s1 3 4 ne ret", 1), ("s1 3 3 ne ret", 0),
                          ("s1 4 4 le ret", 1), ("s1 5 4 le ret", 0),
                          ("s1 -2 -1 lt ret", 1), ("s1 -1 -1 eq ret", 1)]:
            self.assertEqual(run_vm(src), want)
            self.assertEqual(run_js(src), ("ok", want))

    def test_nxfast_text_eq_traps(self):
        # A module with TEXT literals is not textFree, so this
        # exercises nxfast's general loop.
        self.assertEqual(run_fast('s1 "a" "a" eq ret')[0], "Trap")
        self.assertEqual(run_fast('s1 "a" "b" lt ret')[0], "Trap")

    def test_nxfast_numeric_unchanged(self):
        self.assertEqual(run_fast("s1 3 3 eq ret"), ("ok", 1))
        self.assertEqual(run_fast("s1 3 4 lt ret"), ("ok", 1))
        self.assertEqual(run_fast("s1 3 4 ne ret"), ("ok", 1))
        self.assertEqual(run_fast("s1 4 4 le ret"), ("ok", 1))


class TestIsqrt(unittest.TestCase):
    def isq(self, n):
        return f"s1 {n} cl21.1 ret " + ISQRT

    def test_boundaries(self):
        for n, want in [(0, 0), (1, 1), (2, 1), (3, 1), (4, 2),
                        (15, 3), (16, 4), (17, 4), (24, 4), (25, 5),
                        (10 ** 12, 10 ** 6)]:
            self.assertEqual(run_vm(self.isq(n)), want, n)
            self.assertEqual(run_js(self.isq(n)), ("ok", want), n)

    def test_large_exact_on_vm(self):
        self.assertEqual(run_vm(self.isq(10 ** 18)), 10 ** 9)
        self.assertEqual(run_vm(self.isq(2 ** 62)), 2 ** 31)
        self.assertEqual(run_vm(self.isq(2 ** 62 - 1)), 2 ** 31 - 1)
        self.assertEqual(run_vm(self.isq(9223372036854775807)),
                         3037000499)

    def test_negative_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_vm(self.isq(-1))
        self.assertEqual(run_js(self.isq(-1))[0], "Trap")

    def test_named_import(self):
        src = "s1 " + assemble("use:isqrt 15 cl@isqrt.1 ret")
        self.assertEqual(run_vm(src), 3)


class TestSign(unittest.TestCase):
    def sgn(self, x):
        return f"s1 {x} cl22.1 ret " + SIGN

    def test_three_values(self):
        for x, want in [(-7, -1), (-1, -1), (0, 0), (1, 1), (42, 1)]:
            self.assertEqual(run_vm(self.sgn(x)), want, x)
            self.assertEqual(run_js(self.sgn(x)), ("ok", want), x)

    def test_named_import(self):
        src = "s1 " + assemble("use:sign -3 cl@sign.1 ret")
        self.assertEqual(run_vm(src), -1)


class TestStdlibRegistry22(unittest.TestCase):
    def test_names(self):
        self.assertEqual(STDLIB_NAMES["isqrt"], (21, 1))
        self.assertEqual(STDLIB_NAMES["sign"], (22, 1))
        self.assertIn(21, STDLIB_BY_ID)
        self.assertIn(22, STDLIB_BY_ID)


class TestGrammarExamples(unittest.TestCase):
    """The worked examples printed in NX_S_GRAMMAR.md (v2.20/v2.21
    sections) — verified here so the text cannot drift."""

    def check(self, src, want):
        self.assertEqual(plain(run_vm(src)), want)
        self.assertEqual(run_js(src), ("ok", want))

    def test_v220_mvals(self):
        self.check('s1 map "a" 3 set "b" 4 set mvals ret', [3, 4])

    def test_v220_mkeys(self):
        self.check('s1 map "a" 3 set "b" 4 set mkeys ret', ["a", "b"])

    def test_v221_sum(self):
        self.check("s1 lst 1 psh 2 psh 3 psh 4 psh sum ret", 10)

    def test_v221_fold(self):
        src = ('s1 map "a" 3 set "b" 4 set mvals 0 f17 fold ret '
               + ADD)
        self.check(src, 7)


if __name__ == "__main__":
    unittest.main()
