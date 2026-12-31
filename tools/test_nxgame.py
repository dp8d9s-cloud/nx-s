import os, re, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nxweb

PKG = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site.cxp1"), "rb").read()

def get(path, query=None):
    return nxweb.run_page(PKG, {"method": "GET", "path": path, "query": query or {}})

def state_of(body):
    m = re.search(r"/game\?s=(\d+)&", body)
    return int(m.group(1)) if m else None

def digits_of(s):
    out = []
    for _ in range(9):
        out.append(s % 3)
        s //= 3
    return out

class TestGame(unittest.TestCase):
    def test_new_game(self):
        status, body, _ = get("/game")
        self.assertEqual(status, 200)
        self.assertIn("あなたの番です", body)
        self.assertIn("/game?s=0&m=0", body)
    def test_first_move_cpu_takes_center(self):
        status, body, _ = get("/game", {"s": "0", "m": "0"})
        self.assertEqual(status, 200)
        s = state_of(body)
        self.assertIsNotNone(s)
        d = digits_of(s)
        self.assertEqual(d[0], 1)
        self.assertEqual(d[4], 2)
    def test_occupied_cell_ignored(self):
        status, body, _ = get("/game", {"s": "1", "m": "0"})
        self.assertEqual(status, 200)
        self.assertIn("あなたの番です", body)
    def test_cpu_blocks(self):
        status, body, _ = get("/game", {"s": "1", "m": "1"})
        s = state_of(body)
        self.assertEqual(digits_of(s)[2], 2)
    def test_player_win_detected(self):
        status, body, _ = get("/game", {"s": "13288", "m": "2"})
        self.assertIn("あなたの勝ち", body)
    def test_full_game_completes(self):
        status, body, _ = get("/game")
        s = state_of(body)
        for _ in range(6):
            if any(w in body for w in ("勝ち", "引き分け")):
                break
            m = re.search(r"/game\?s=\d+&m=(\d+)", body)
            self.assertIsNotNone(m)
            status, body, _ = get("/game", {"s": str(s), "m": m.group(1)})
            s = state_of(body)
        self.assertTrue(any(w in body for w in ("勝ち", "引き分け")))

if __name__ == "__main__":
    unittest.main()
