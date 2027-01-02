import subprocess, sys, tempfile, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unittest
from nx import with_checksum
from nxc import transpile

def run_c(source, runs=1):
    c = transpile(with_checksum(source), runs=runs)
    with tempfile.TemporaryDirectory() as d:
        src, exe = os.path.join(d, "p.c"), os.path.join(d, "p")
        open(src, "w").write(c)
        subprocess.run(["gcc", "-O2", "-fwrapv", "-o", exe, src, "-lm"],
                       check=True, capture_output=True)
        r = subprocess.run([exe], capture_output=True, text=True)
        return r

class TestNxC(unittest.TestCase):
    def test_join(self):
        self.assertEqual(run_c(
            's1 lst "ab" psh "cd" psh "ef" psh "-" join ret'
        ).stdout.strip(), "ab-cd-ef")

    def test_split_join_roundtrip(self):
        self.assertEqual(run_c(
            's1 "a,b,,c" "," split "," join ret'
        ).stdout.strip(), "a,b,,c")

    def test_split_get_text(self):
        self.assertEqual(run_c(
            's1 "x:y:z" ":" split 1 get ret'
        ).stdout.strip(), "y")

    def test_arith(self):
        self.assertEqual(run_c("s1 7 5 + 3 * ret").stdout.strip(), "36")
    def test_loop(self):
        self.assertEqual(run_c(
            "s1 5 >0 0 >1 <0 <1 + >1 <0 1 - >0 <0 0 eq ?17 j4 <1 ret"
        ).stdout.strip(), "15")
    def test_factorial_recursion(self):
        self.assertEqual(run_c(
            "s1 5 cl1.1 ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret"
        ).stdout.strip(), "120")
    def test_modulo_loop(self):
        self.assertEqual(run_c(
            "s1 1 >0 0 >1 100 <0 lt ?25 <1 <0 3 * + dup 1000 / 1000 * - "
            ">1 <0 1 + >0 j4 <1 ret").stdout.strip(), "150")
    def test_div_zero_traps(self):
        r = run_c("s1 1 0 / ret")
        self.assertEqual(r.returncode, 3)
        self.assertIn("trap", r.stderr)
    def test_unsupported_rejected(self):
        # JSON stays unsupported in the C AOT (Round 23 scope);
        # maps are supported since Round 23.
        with self.assertRaises(Exception):
            transpile(with_checksum('s1 "{}" jparse ret'))
    def test_text_concat_len(self):
        self.assertEqual(run_c(
            's1 "Hello, " "世界" cat tlen ret').stdout.strip(), "9")
    def test_text_slice(self):
        self.assertEqual(run_c(
            's1 "あいうえお" 1 3 tslice ret').stdout.strip(), "いう")
    def test_text_char(self):
        self.assertEqual(run_c('s1 "A" 0 tchar ret').stdout.strip(), "65")
    def test_escape(self):
        self.assertEqual(run_c(
            's1 "<b>&" esc ret').stdout.strip(), "&lt;b&gt;&amp;")
    def test_parse_and_stringify(self):
        self.assertEqual(run_c(
            's1 "123" num 1 + str txt ret').stdout.strip(), "124")
    def test_text_function(self):
        self.assertEqual(run_c(
            's1 "ab" cl1.1 ret fn1.1 dup cat ret').stdout.strip(), "abab")
    def test_builder_last_seg_cache(self):
        # Round 18: the C builder caches its last segment (promoted
        # bs{k} local / NxBuilder.last). These shapes pin the cache's
        # edge cases against hand-computed results: finish is
        # non-destructive (adds continue after it), a repeated slice
        # takes the rep path then the append path, adjacent slices
        # of one literal take the contiguity merge, empty chunks are
        # skipped, and two builders keep independent caches.
        from nxasm import assemble
        def asm(body):
            return "s1 " + assemble(body)
        self.assertEqual(run_c(asm(
            'bnew >0 <0 "ab" badd >0 <0 bfin tlen >2 <0 "cd" badd >0 '
            '<0 bfin ret')).stdout.strip(), "abcd")
        self.assertEqual(run_c(asm(
            'bnew >0 <0 "0123456789" 0 4 tslice badd >0 '
            '<0 "0123456789" 0 4 tslice badd >0 <0 bfin ret')
        ).stdout.strip(), "01230123")
        self.assertEqual(run_c(asm(
            'bnew >0 <0 "0123456789" 0 5 tslice badd >0 '
            '<0 "0123456789" 5 10 tslice badd >0 <0 bfin ret')
        ).stdout.strip(), "0123456789")
        self.assertEqual(run_c(asm(
            'bnew >0 <0 "" badd >0 <0 "ab" badd >0 <0 "" badd >0 '
            '<0 "ab" badd >0 <0 bfin ret')).stdout.strip(), "abab")
        self.assertEqual(run_c(asm(
            'bnew >0 bnew >1 <0 "x" badd >0 <1 "y" badd >1 '
            '<0 "x" badd >0 <1 "y" badd >1 <0 bfin <1 bfin cat ret')
        ).stdout.strip(), "xxyy")
    def test_builder_segment_block_switch(self):
        # 600 distinct segments cross the 512-segment block boundary;
        # the cached last segment must follow the block switch.
        from nxasm import assemble
        big = "abcdefghijklmnopqrstuvwxyz" * 50
        body = ('bnew >0 0 >1 @loop <1 600 lt ?@body j@end @body '
                '<0 "%s" <1 2 * <1 2 * 2 + tslice badd >0 '
                '<1 1 + >1 j@loop @end <0 bfin ret' % big)
        expected = "".join(big[2 * i:2 * i + 2] for i in range(600))
        self.assertEqual(run_c("s1 " + assemble(body)).stdout.strip(),
                         expected)
    def test_list_sort_print(self):
        self.assertEqual(run_c(
            "s1 lst 5 psh 1 psh 4 psh sort ret").stdout.strip(), "1,4,5")
    def test_list_get(self):
        self.assertEqual(run_c(
            "s1 lst 10 psh 20 psh 30 psh 2 get ret").stdout.strip(), "30")
    def test_list_growth_beyond_capacity(self):
        # >8 elements forces the C list buffer to grow (realloc path);
        # expected value cross-checked against the Python VM and JS.
        self.assertEqual(run_c(
            "s1 lst >2 0 >1 <1 18 lt ?9 j24 <2 <1 37 * 11 + 100 mod psh "
            "drp <1 1 + >1 j4 <2 sort >2 0 >3 0 >4 <3 <2 len lt ?37 j52 "
            "<4 <2 <3 get <3 1 + * + >4 <3 1 + >3 j31 <4 ret"
        ).stdout.strip(), "10851")
    def test_slice_trap(self):
        r = run_c('s1 "ab" 0 5 tslice ret')
        self.assertEqual(r.returncode, 3)

    def test_sqrt_check_elided_for_nonneg_const(self):
        # F64_CONST >= 0: the domain check can never fire, so the
        # float sign analysis elides it; the result is unchanged.
        c = transpile(with_checksum("s1 2.25 fsqrt fstr ret"))
        self.assertNotIn("0x65", c)
        self.assertEqual(run_c("s1 2.25 fsqrt fstr ret").stdout.strip(),
                         "1.5")

    def test_sqrt_check_elided_for_i2f_of_nonneg(self):
        # i2f of a provably non-negative int (the float bench
        # kernel's shape): check elided, result unchanged.
        c = transpile(with_checksum("s1 9 i2f fsqrt fstr ret"))
        self.assertNotIn("0x65", c)
        self.assertEqual(run_c("s1 9 i2f fsqrt fstr ret").stdout.strip(),
                         "3")

    def test_sqrt_check_kept_for_negative_const(self):
        # F64_CONST < 0: check must stay and must trap at runtime.
        c = transpile(with_checksum("s1 -1.0 fsqrt ret"))
        self.assertIn("0x65", c)
        r = run_c("s1 -1.0 fsqrt ret")
        self.assertEqual(r.returncode, 3)
        self.assertIn("trap", r.stderr)

    def test_sqrt_check_kept_for_sub_result(self):
        # F64_SUB can produce a negative value: check stays, and
        # the runtime trap fires exactly as the VM's does.
        c = transpile(with_checksum("s1 1.0 2.0 f- fsqrt ret"))
        self.assertIn("0x65", c)
        r = run_c("s1 1.0 2.0 f- fsqrt ret")
        self.assertEqual(r.returncode, 3)

    def test_sqrt_of_sqrt_elided(self):
        # An F64_SQRT output is >= 0 or NaN, so a second sqrt needs
        # no check either; NaN still propagates (no trap).
        c = transpile(with_checksum("s1 16.0 fsqrt fsqrt fstr ret"))
        self.assertNotIn("0x65", c)
        self.assertEqual(
            run_c("s1 16.0 fsqrt fsqrt fstr ret").stdout.strip(), "2")

if __name__ == "__main__":
    unittest.main()
