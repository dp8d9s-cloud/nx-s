import os, re, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nxweb

PKG = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site.cxp1"), "rb").read()

def get(query):
    return nxweb.run_page(PKG, {"method": "GET", "path": "/guess", "query": query})

def target(room):
    return ((room * 911 + 3571) % 1000003) % 100 + 1

class TestGuess(unittest.TestCase):
    def test_room_entry(self):
        status, body, _ = nxweb.run_page(PKG, {"method": "GET", "path": "/guess", "query": {}})
        self.assertIn("部屋番号を決めてください", body)
    def test_hint_bigger(self):
        t = target(42)
        guess = t - 1 if t > 1 else t + 1
        status, body, _ = get({"room": "42", "g": str(guess), "t": "0"})
        self.assertIn("もっと大きい数です" if guess < t else "もっと小さい数です", body)
    def test_win(self):
        t = target(7)
        status, body, _ = get({"room": "7", "g": str(t), "t": "4"})
        self.assertIn("正解", body)
        self.assertIn("5 回で当てました", body)
    def test_binary_search_wins(self):
        # play optimally via the page itself: parse hint each round
        room = "123"
        lo, hi, tries = 1, 100, 0
        body = None
        while tries < 10:
            g = (lo + hi) // 2
            status, body, _ = get({"room": room, "g": str(g), "t": str(tries)})
            tries += 1
            if "正解" in body:
                break
            if "もっと大きい" in body:
                lo = g + 1
            else:
                hi = g - 1
        self.assertIn("正解", body)
        self.assertLessEqual(tries, 7)

if __name__ == "__main__":
    unittest.main()
