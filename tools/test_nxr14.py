"""Round 15 tests: jparse TEXT parity (item 1), map shorthand sugar
(item 3), trap diagnostics (item 4)."""
import os, subprocess, tempfile, unittest
sys_path = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, sys_path)
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from nxasm import assemble

TOOLS = sys_path


def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src))).return_value


def run_js(src):
    full = with_checksum(src)
    js = ('import { runProgram } from "./nxs.mjs";\n'
          f'const r = runProgram({full!r});\n'
          'console.log(typeof r === "object" && r !== null && "s" in r '
          '? r.s : r);\n')
    with tempfile.NamedTemporaryFile(
            "w", suffix=".mjs", dir=TOOLS, delete=False) as fh:
        fh.write(js)
        path = fh.name
    try:
        r = subprocess.run(["node", path], capture_output=True,
                           text=True, cwd=TOOLS)
    finally:
        os.unlink(path)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[:400])
    return r.stdout.strip()


def run_js_err(src):
    """Run in nxs.mjs expecting a Trap; return the error message."""
    full = with_checksum(src)
    js = ('import { runProgram } from "./nxs.mjs";\n'
          'try {\n'
          f'  runProgram({full!r});\n'
          '  console.log("NO-TRAP");\n'
          '} catch (e) { console.log("TRAP: " + e.message); }\n')
    with tempfile.NamedTemporaryFile(
            "w", suffix=".mjs", dir=TOOLS, delete=False) as fh:
        fh.write(js)
        path = fh.name
    try:
        r = subprocess.run(["node", path], capture_output=True,
                           text=True, cwd=TOOLS)
    finally:
        os.unlink(path)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[:400])
    return r.stdout.strip()


class TestJparseTextParity(unittest.TestCase):
    """Item 1: strings produced by jparse are TEXT on every runtime,
    so TEXT consumers (esc/cat/xeq/tlen/split/...) accept them."""

    CASES = [
        # jparse -> esc chain (the SNS-shaped bug: JSON value into HTML)
        ('s1 "{\\"h\\":\\"<b>&\\"}" jparse "h" mget esc ret',
         "&lt;b&gt;&amp;"),
        # jparse -> cat
        ('s1 "\\"ab\\"" jparse "cd" cat ret', "abcd"),
        # jparse -> xeq
        ('s1 "\\"zz\\"" jparse "zz" xeq ret', "1"),
        # jparse -> tlen (code points)
        ('s1 "\\"hello\\"" jparse tlen ret', "5"),
        # nested: array of strings, get + esc
        ('s1 "[\\"<x>\\",\\"y\\"]" jparse 0 get esc ret', "&lt;x&gt;"),
        # jparse -> split on a parsed separator value
        ('s1 "{\\"s\\":\\"a,b\\",\\"d\\":\\",\\"}" jparse >0 '
         '<0 "s" mget <0 "d" mget split len ret', "2"),
        # round trip still fine
        ('s1 "{\\"t\\":\\"v\\"}" jparse jstr ret', '{"t":"v"}'),
    ]

    def test_vm(self):
        for src, want in self.CASES:
            self.assertEqual(str(run(src)), want, msg=src)

    def test_js(self):
        for src, want in self.CASES:
            self.assertEqual(run_js(src), want, msg=src)


class TestMapShorthand(unittest.TestCase):
    """Item 3 (v2.19): g"k" / s"k" / h"k" / d"k" compile to the same
    MAP_GET / MAP_SET / MAP_HAS / MAP_DEL as the long forms."""

    PAIRS = [
        # (long form, shorthand form, expected)
        ('s1 "{\\"a\\":10,\\"b\\":20,\\"c\\":12}" jparse >0 '
         '<0 "a" mget <0 "b" mget + <0 "c" mget + ret',
         's1 "{\\"a\\":10,\\"b\\":20,\\"c\\":12}" jparse >0 '
         '<0 g"a" <0 g"b" + <0 g"c" + ret', "42"),
        ('s1 map >0 <0 "name" "taro" set <0 "age" 30 set <0 jstr ret',
         's1 map >0 <0 "taro" s"name" 30 s"age" <0 jstr ret',
         '{"name":"taro","age":30}'),
        ('s1 map >0 <0 "k" 7 set <0 "k" has <0 "zz" has + ret',
         's1 map >0 <0 7 s"k" <0 h"k" <0 h"zz" + ret', "1"),
        ('s1 map >0 <0 "k" 7 set <0 "k" mdel <0 "k" has ret',
         's1 map >0 <0 7 s"k" <0 d"k" <0 h"k" ret', "0"),
        # overwrite via shorthand keeps one entry
        ('s1 map >0 <0 "k" 1 set <0 "k" 2 set <0 "k" mget ret',
         's1 map >0 <0 1 s"k" 2 s"k" <0 g"k" ret', "2"),
    ]

    def test_escaped_key_read_from_json(self):
        # Keys outside the SAFE_TOKEN shape (e.g. containing a quote)
        # can only enter a map via jparse; both spellings read them.
        bs, q = chr(92), chr(34)
        json_text = "{" + q + "a" + bs + q + "b" + q + ":5}"

        def lit(text):
            return q + text.replace(bs, bs * 2).replace(q, bs + q) + q

        key = "a" + q + "b"
        lng = f"s1 {lit(json_text)} jparse {lit(key)} mget ret"
        sht = f"s1 {lit(json_text)} jparse g{lit(key)} ret"
        self.assertEqual(str(run(lng)), "5")
        self.assertEqual(str(run(sht)), "5")
        self.assertEqual(run_js(sht), "5")

    def test_vm_equivalence(self):
        for lng, sht, want in self.PAIRS:
            self.assertEqual(str(run(lng)), want, msg=lng)
            self.assertEqual(str(run(sht)), want, msg=sht)

    def test_js_equivalence(self):
        for lng, sht, want in self.PAIRS:
            self.assertEqual(run_js(sht), want, msg=sht)

    def test_traps(self):
        for src in ('s1 map g"nope" ret',      # missing key
                    's1 5 g"a" ret',           # not a map
                    's1 map 1 s"k" d"zz" ret',  # delete missing key
                    ):
            with self.assertRaises(ChaXVmTrap, msg=src):
                run(src)

    def test_bad_key_forms_rejected(self):
        from nx import NxError
        for src in ('s1 map g"a b" ret',   # space in key: long form only
                    's1 map g"a ret',      # unterminated
                    ):
            with self.assertRaises(NxError, msg=src):
                run(src)


class TestTrapDiagnostics(unittest.TestCase):
    """Item 4: trap messages name the faulting instruction.
    VM: bytecode pc + opcode name. JS: source item index + token."""

    def test_vm_message_has_location(self):
        with self.assertRaises(ChaXVmTrap) as cm:
            run('s1 1 0 / ret')
        msg = str(cm.exception)
        self.assertIn("division by zero", msg)
        self.assertIn("pc=2", msg)
        self.assertIn("I64_DIV", msg)

    def test_js_message_has_location(self):
        out = run_js_err('s1 1 0 / ret')
        self.assertTrue(out.startswith("TRAP: "), out)
        self.assertIn("division by zero", out)
        self.assertIn("item 2", out)
        self.assertIn("/", out)

    def test_try_code_stays_one(self):
        # v2.12 contract: the handler still receives code 1.
        src = "s1 " + assemble("try@h 1 0 / ret @h >9 <9 ret")
        self.assertEqual(run(src), 1)
        self.assertEqual(run_js(src), "1")


if __name__ == "__main__":
    unittest.main()
