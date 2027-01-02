import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nxweb

PKG = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site.cxp1"), "rb").read()

def get(path, query=None):
    return nxweb.run_page(PKG, {"method": "GET", "path": path, "query": query or {}})

class TestSite(unittest.TestCase):
    def test_home(self):
        status, body, _ = get("/")
        self.assertEqual(status, 200)
        self.assertIn("NX-S", body)
        self.assertIn("ゲスト", body)
    def test_home_name_escaped(self):
        status, body, _ = get("/", {"name": "<b>x</b>"})
        self.assertEqual(status, 200)
        self.assertIn("&lt;b&gt;", body)
        self.assertNotIn("<b>x</b>", body)
    def test_fact(self):
        status, body, _ = get("/fact", {"n": "5"})
        self.assertEqual(status, 200)
        self.assertIn("5 × 4 × 3 × 2 × 1 = 120", body)
    def test_fact_default_and_zero(self):
        self.assertIn("120", get("/fact")[1])
        self.assertIn("0!", get("/fact", {"n": "0"})[1])
    def test_fact_big(self):
        self.assertIn("20 まで", get("/fact", {"n": "21"})[1])
    def test_fib(self):
        status, body, _ = get("/fib", {"n": "10"})
        self.assertEqual(status, 200)
        self.assertIn("0, 1, 1, 2, 3, 5, 8, 13, 21, 34", body)
    def test_prime(self):
        self.assertIn("素数です", get("/prime", {"n": "97"})[1])
        body = get("/prime", {"n": "91"})[1]
        self.assertIn("91 = 7 × 13", body)
    def test_bench_about(self):
        self.assertIn("1,152", get("/bench")[1])
        self.assertIn("CHA-X/PL", get("/about")[1])
    def test_sort(self):
        status, body, _ = get("/sort", {"q": "5 2 9 1 7"})
        self.assertEqual(status, 200)
        self.assertIn("1 2 5 7 9", body)
        self.assertIn("入力： 5 2 9 1 7", body)
    def test_sort_default_and_numeric_order(self):
        # default q is "5 2 9 1 7"; sort is numeric, not lexical
        self.assertIn("1 2 5 7 9", get("/sort")[1])
        self.assertIn("9 10 100", get("/sort", {"q": "100 9 10"})[1])
    def test_sort_invalid_token_fails_closed(self):
        # A non-numeric token traps in `num`; since Round 22 the
        # host answers 400 with a short sanitized reason (no pc /
        # opcode diagnostics, no raw input echoed). The program
        # still produces no page (fail-closed).
        status, body, _ = get("/sort", {"q": "3 abc 1"})
        self.assertEqual(status, 400)
        self.assertTrue(body.startswith("bad request:"))
        self.assertNotIn("abc", body)
        self.assertNotIn("pc=", body)
    def test_scoreboard_copy_r11(self):
        # Round 11 text absolutes (11.2 vs 12.0) were retracted in
        # Rounds 17/18; the site must cite the preserved-harness
        # numbers (bench_all: text 3.17 vs 3.47 us/rep) instead.
        home = get("/")[1]
        bench = get("/bench")[1]
        self.assertNotIn("11.2", home)
        self.assertNotIn("11.2", bench)
        self.assertIn("3.17 vs 3.47", home)
        self.assertIn("3.17", bench)
        self.assertIn("3.47", bench)
    def test_404(self):
        status, body, _ = get("/nope")
        self.assertEqual(status, 404)
        self.assertIn("404", body)

if __name__ == "__main__":
    unittest.main()
