"""Round 20 (R9) stdlib additions: fn19 repeat / fn20 index_of.

Both are plain NX-S stdlib sections (no new opcodes), carried over
from the original R5 sketch. repeat(text, n) is a `cat` loop, so the
TEXT cap bounds it fail-closed; index_of(list, v) is int-element
only (`eq` traps on TEXT elements).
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

REPEAT = " ".join(STDLIB_BY_ID[19])
INDEX_OF = " ".join(STDLIB_BY_ID[20])


def run_vm(src, **kw):
    pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    return ChaXReferenceVm(**kw).execute_package_bytes(pkg).return_value


def _run_js_module(module, src, is_async):
    harness = os.path.join(TOOLS, "_r20_harness.mjs")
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


def plain(v):
    return str(v) if type(v).__name__ == "ChaXText" else v


class TestRepeat(unittest.TestCase):
    def rep(self, args):
        return f"s1 {args} cl19.2 ret " + REPEAT

    def test_basic(self):
        self.assertEqual(plain(run_vm(self.rep('"ab" 3'))), "ababab")
        self.assertEqual(run_js(self.rep('"ab" 3')), ("ok", "ababab"))

    def test_zero_and_negative_count(self):
        self.assertEqual(plain(run_vm(self.rep('"x" 0'))), "")
        self.assertEqual(plain(run_vm(self.rep('"x" -5'))), "")
        self.assertEqual(run_js(self.rep('"x" 0')), ("ok", ""))

    def test_empty_text(self):
        self.assertEqual(plain(run_vm(self.rep('"" 5'))), "")

    def test_unicode(self):
        self.assertEqual(plain(run_vm(self.rep('"あ" 3'))), "あああ")

    def test_one(self):
        self.assertEqual(plain(run_vm(self.rep('"xyz" 1'))), "xyz")

    def test_text_cap_traps(self):
        # 2 chars x 20000 = 40000 > 32768 TEXT cap: fail-closed trap.
        src = self.rep('"ab" 20000')
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src)[0], "Trap")

    def test_named_import(self):
        src = "s1 " + assemble('use:repeat "ab" 3 cl@repeat.2 ret')
        self.assertEqual(plain(run_vm(src)), "ababab")


class TestIndexOf(unittest.TestCase):
    def idx(self, build, v):
        return f"s1 lst {build} {v} cl20.2 ret " + INDEX_OF

    def test_found(self):
        src = self.idx("10 psh 20 psh 30 psh", "20")
        self.assertEqual(run_vm(src), 1)
        self.assertEqual(run_js(src), ("ok", 1))

    def test_first_of_duplicates(self):
        self.assertEqual(run_vm(self.idx("7 psh 7 psh 7 psh", "7")), 0)

    def test_last(self):
        self.assertEqual(run_vm(self.idx("1 psh 2 psh 3 psh", "3")), 2)

    def test_not_found(self):
        src = self.idx("10 psh 20 psh", "99")
        self.assertEqual(run_vm(src), -1)
        self.assertEqual(run_js(src), ("ok", -1))

    def test_empty_list(self):
        src = "s1 lst 1 cl20.2 ret " + INDEX_OF
        self.assertEqual(run_vm(src), -1)

    def test_text_elements_out_of_contract(self):
        # index_of is int-element only. The normative VM traps on
        # `eq` with TEXT operands (fail-closed). nxs.mjs cannot
        # reproduce that type trap (its `eq` is JS ===, and distinct
        # TextVal instances never match), so JS returns -1 instead —
        # the documented VM/JS type-discipline asymmetry; it never
        # produces a false match, and int results agree everywhere.
        src = 's1 lst "a" psh "a" cl20.2 ret ' + INDEX_OF
        with self.assertRaises(ChaXVmTrap):
            run_vm(src)
        self.assertEqual(run_js(src), ("ok", -1))

    def test_named_import(self):
        src = "s1 " + assemble(
            "use:index_of lst 4 psh 5 psh 5 cl@index_of.2 ret")
        self.assertEqual(run_vm(src), 1)


class TestRegistry(unittest.TestCase):
    def test_names(self):
        self.assertEqual(STDLIB_NAMES["repeat"], (19, 2))
        self.assertEqual(STDLIB_NAMES["index_of"], (20, 2))
        self.assertIn(19, STDLIB_BY_ID)
        self.assertIn(20, STDLIB_BY_ID)


if __name__ == "__main__":
    unittest.main()
