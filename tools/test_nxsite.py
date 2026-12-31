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
    def test_404(self):
        status, body, _ = get("/nope")
        self.assertEqual(status, 404)
        self.assertIn("404", body)

if __name__ == "__main__":
    unittest.main()
