"""Round 23 (item A): C AOT coverage for MAP_* / FOLD / CALL_IND /
TEXT_SORT / TEXT_REGEX_FIND / LIST_SUM, verified against the
reference VM case by case (values, boundaries, traps).

Also covers the typed-candidacy soundness fix found on the way in:
an identity function over a list (or TEXT, or map) used to receive
an int64_t-typed signature in the C AOT and segfault / return
garbage, because _typed_candidates defaulted an unwritten argument
register to int without consulting the whole-module inference.
_typed_candidates now cross-checks parameter and return kinds
against _infer (and, in modules that dispatch indirectly, requires
every kind to be proven), failing closed to the boxed path.

Print-format note: the C main prints int lists comma-joined and
maps as {k:v,...}; a TEXT list's elements have no C print form
(pre-existing limitation), so TEXT-list results are compared
through element extraction (get/len), never as whole lists.
"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxc import transpile
from nxstack import compile_nxs_package
from nxstdlib import STDLIB_BY_ID
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap, ChaXText

REG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "spec", "chax_web_registry.json")
ADD = " ".join(STDLIB_BY_ID[17])
MUL = " ".join(STDLIB_BY_ID[18])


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
        return r


def fmt(v):
    if isinstance(v, ChaXText):
        return str(v)
    if isinstance(v, list):
        return ",".join(fmt(x) for x in v)
    if isinstance(v, dict):
        if not v:
            return "{}"
        parts = []
        for k, val in v.items():
            ks = str(k) if isinstance(k, ChaXText) else str(k)
            parts.append(f"{ks}:{fmt(val)}")
        return "{" + ",".join(parts) + "}"
    return str(v)


class Parity:
    def assertSame(self, src, want=None):
        vm = fmt(run_vm(src))
        r = run_c(src)
        self.assertEqual(r.returncode, 0, (src, r.stderr))
        self.assertEqual(r.stdout.strip(), vm, src)
        if want is not None:
            self.assertEqual(vm, want, src)

    def assertTrapBoth(self, src):
        with self.assertRaises(ChaXVmTrap, msg=src):
            run_vm(src)
        r = run_c(src)
        self.assertEqual(r.returncode, 3, (src, r.stdout, r.stderr))
        self.assertIn("trap", r.stderr)


class TestMaps(Parity, unittest.TestCase):
    def test_set_get_text_key(self):
        self.assertSame('s1 map 1 "one" set 2 "two" set 1 mget ret',
                        "one")

    def test_set_get_int_key(self):
        self.assertSame("s1 map 7 70 set 8 80 set 8 mget ret", "80")

    def test_overwrite_keeps_len_and_position(self):
        self.assertSame(
            's1 map 1 "one" set 1 "uno" set mlen ret', "1")

    def test_mlen_has(self):
        self.assertSame('s1 map 1 "one" set 2 "two" set mlen ret', "2")
        self.assertSame('s1 map 1 "one" set 9 has ret', "0")
        self.assertSame('s1 map 1 "one" set 1 has ret', "1")

    def test_float_key_matches_int_key_on_read(self):
        # Python dict semantics: 1.0 hashes equal to 1.
        self.assertSame('s1 map 1 "one" set 1.0 has ret', "1")
        self.assertSame('s1 map 1 "one" set 1.0 mget ret', "one")

    def test_mdel(self):
        self.assertSame(
            's1 map "a" 1 set "b" 2 set dup "a" mdel mlen ret', "1")

    def test_mvals_mkeys(self):
        self.assertSame(
            's1 map "x" 10 set "y" 20 set mvals sum ret', "30")
        self.assertSame(
            's1 map "x" 10 set "y" 20 set mkeys len ret', "2")
        self.assertSame(
            's1 map "x" 10 set "y" 20 set mkeys 0 get ret', "x")

    def test_empty_map_print(self):
        self.assertSame("s1 map ret", "{}")

    def test_map_print_int_pairs(self):
        self.assertSame("s1 map 1 10 set 2 20 set ret", "{1:10,2:20}")

    def test_get_missing_traps(self):
        self.assertTrapBoth('s1 map "a" 1 set "zzz" mget ret')

    def test_del_missing_traps(self):
        self.assertTrapBoth('s1 map "a" 1 set dup "zz" mdel ret')

    def test_unsafe_key_traps(self):
        self.assertTrapBoth('s1 map "bad key!" 1 set ret')
        self.assertTrapBoth('s1 map "" 1 set ret')

    def test_float_key_write_traps(self):
        self.assertTrapBoth('s1 map 1.0 "one" set ret')

    def test_map_ops_on_non_map_trap(self):
        self.assertTrapBoth("s1 lst mlen ret")
        self.assertTrapBoth("s1 5 6 mget ret")


class TestListSum(Parity, unittest.TestCase):
    def test_sum(self):
        self.assertSame("s1 lst 1 psh 2 psh 3 psh sum ret", "6")

    def test_sum_empty(self):
        self.assertSame("s1 lst sum ret", "0")

    def test_sum_negative(self):
        self.assertSame("s1 lst -5 psh 5 psh sum ret", "0")

    def test_sum_text_element_traps(self):
        self.assertTrapBoth('s1 lst "x" psh sum ret')

    def test_sum_non_list_traps(self):
        self.assertTrapBoth("s1 5 sum ret")


class TestTextSort(Parity, unittest.TestCase):
    def test_tsort_extract(self):
        base = 's1 lst "banana" psh "apple" psh "cherry" psh tsort'
        self.assertSame(base + " 0 get ret", "apple")
        self.assertSame(base + " 2 get ret", "cherry")
        self.assertSame(base + " len ret", "3")

    def test_tsort_codepoint_order(self):
        # UTF-8 byte order == code point order: "aa" < "b" < "あ"
        base = 's1 lst "b" psh "あ" psh "aa" psh tsort'
        self.assertSame(base + " 0 get ret", "aa")
        self.assertSame(base + " 1 get ret", "b")
        self.assertSame(base + " 2 get ret", "あ")

    def test_tsort_keeps_source_list(self):
        self.assertSame(
            's1 lst "b" psh "a" psh dup tsort drp 0 get ret', "b")

    def test_tsort_int_elements_trap(self):
        self.assertTrapBoth("s1 lst 1 psh 2 psh tsort ret")

    def test_tsort_non_list_traps(self):
        self.assertTrapBoth('s1 "ab" tsort ret')


class TestFold(Parity, unittest.TestCase):
    def test_fold_stdlib_add_mul(self):
        self.assertSame(
            "s1 lst 1 psh 2 psh 3 psh 4 psh 0 f17 fold ret " + ADD, "10")
        self.assertSame(
            "s1 lst 1 psh 2 psh 3 psh 4 psh 1 f18 fold ret " + MUL, "24")

    def test_fold_local_fn(self):
        self.assertSame(
            "s1 lst 1 psh 2 psh 3 psh 0 f1 fold ret fn1.2 dup * + ret",
            "14")

    def test_fold_empty_returns_init(self):
        self.assertSame(
            "s1 lst 42 f1 fold ret fn1.2 + ret", "42")

    def test_fold_list_accumulator(self):
        self.assertSame(
            "s1 lst 1 psh 2 psh 3 psh lst f1 fold len ret "
            "fn1.2 <0 <1 dup * psh ret", "3")

    def test_fold_map_accumulator(self):
        self.assertSame(
            's1 lst 1 psh 2 psh 3 psh map 0 s"a" f1 fold "a" mget ret '
            'fn1.2 <0 dup "a" mget <1 + s"a" ret', "6")

    def test_fold_unknown_fid_traps(self):
        self.assertTrapBoth(
            "s1 lst 1 psh 0 f9 fold ret fn1.2 + ret")

    def test_fold_wrong_argc_traps(self):
        self.assertTrapBoth(
            "s1 lst 1 psh 0 f1 fold ret fn1.1 ret")
        # argc is validated even when the list is empty
        self.assertTrapBoth(
            "s1 lst 0 f1 fold ret fn1.1 ret")

    def test_fold_non_list_traps(self):
        self.assertTrapBoth("s1 5 0 f1 fold ret fn1.2 + ret")


class TestCallInd(Parity, unittest.TestCase):
    def test_clv1(self):
        self.assertSame("s1 21 f1 clv1 ret fn1.1 dup + ret", "42")

    def test_clv2(self):
        self.assertSame("s1 3 4 f1 clv2 ret fn1.2 + ret", "7")

    def test_clv0(self):
        self.assertSame("s1 f1 clv0 ret fn1.0 99 ret", "99")

    def test_clv_computed_fid(self):
        self.assertSame(
            "s1 7 >8 1 >9 <8 <9 clv1 ret fn1.1 dup * ret", "49")

    def test_clv_unknown_fid_traps(self):
        self.assertTrapBoth("s1 5 f9 clv1 ret fn1.1 ret")

    def test_clv_argc_mismatch_traps(self):
        self.assertTrapBoth("s1 3 4 f1 clv2 ret fn1.1 ret")
        self.assertTrapBoth("s1 3 f1 clv1 ret fn1.2 + ret")


class TestRegex(Parity, unittest.TestCase):
    def check(self, text, pat, want):
        src = f's1 "{text}" "{pat}" rxf ret'
        self.assertSame(src, str(want))

    def test_basic(self):
        self.check("hello123", "[0-9]+", 5)
        self.check("hello", "[0-9]+", -1)
        self.check("a1b2", "[0-9]", 1)
        self.check("aaab", "a*b", 0)
        self.check("abc123def", "[a-z]+[0-9]", 0)

    def test_anchors_groups_alternation(self):
        self.check("xyz", "^(x)(y|z)$", -1)
        self.check("xy", "^(x)(y|z)$", 0)
        self.check("b", "a|", 0)
        self.check("color", "colou?r", 0)
        self.check("abc", "[^a]b", -1)
        self.check("xbc", "[^a]b", 0)

    def test_bounds(self):
        self.check("abc", "a{2,3}", -1)
        self.check("aaaa", "a{2,3}", 0)
        self.check("a", "a{3}", -1)
        self.check("aaa", "a{3}", 0)
        self.check("aa", "a{2,}", 0)
        self.check("a", "a{2,}", -1)
        self.check("aaaa", "a{,2}", 0)

    def test_classes_and_dot(self):
        self.check("a1b2", "\\\\d", 1)
        self.check(" x ", "\\\\s", 0)
        self.check("ab", ".", 0)
        self.check("", ".", -1)
        self.check("", "a*", 0)
        self.check("a.c", "a\\\\.c", 0)
        self.check("axc", "a\\\\.c", -1)

    def test_unicode_positions_are_codepoints(self):
        self.check("こんにちは世界", "世界", 5)
        self.check("あいう", "^.い", 0)

    def test_leftmost(self):
        self.check("baab", "a+", 1)
        self.check("aa", "a|aa", 0)

    def test_bad_patterns_trap(self):
        for pat in ("(", "[a-", "a{1,2000}", "a{3,2}", "*a", "a\\\\"):
            src = f's1 "x" "{pat}" rxf ret'
            self.assertTrapBoth(src)

    def test_pattern_too_long_traps(self):
        pat = "a" * 129
        self.assertTrapBoth(f's1 "x" "{pat}" rxf ret')

    def test_non_text_operands_trap(self):
        self.assertTrapBoth("s1 5 6 rxf ret")


class TestIdentityRegression(Parity, unittest.TestCase):
    """The pre-Round-23 bug: pass-through functions over non-int
    values were mis-typed as int64_t in the C AOT."""

    def test_list_identity(self):
        self.assertSame(
            "s1 lst 1 psh 2 psh cl1.1 len ret fn1.1 ret", "2")

    def test_text_identity(self):
        self.assertSame('s1 "abcd" cl1.1 ret fn1.1 ret', "abcd")

    def test_map_identity(self):
        self.assertSame(
            's1 map "k" 7 set cl1.1 "k" mget ret fn1.1 ret', "7")

    def test_int_identity_still_fast(self):
        self.assertSame("s1 40 cl1.1 2 + ret fn1.1 ret", "42")


class TestStillRejected(unittest.TestCase):
    def test_json_and_try_stay_rejected(self):
        for src in ('s1 "{}" jparse ret',
                    "s1 try0 1 endtry ret"):
            with self.assertRaises(Exception, msg=src):
                transpile(with_checksum(src))


if __name__ == "__main__":
    unittest.main()
