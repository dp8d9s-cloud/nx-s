import unittest
from pathlib import Path

from nx import NxError, with_checksum
from nxstack import compile_nxs, compile_nxs_package
from nxweb import run_page, validate_response

REG = Path(__file__).resolve().parent.parent / "spec" / "chax_web_registry.json"

GREETING = (
    's1 7 1 cap0 val >0 <0 "query" mget >1 <1 "name" has ?16 '
    '"guest" >2 j20 <1 "name" mget >2 <2 esc >2 '
    '"<h1>Hello, " <2 cat "!</h1>" cat >3 '
    'map "status" 200 set "body" <3 set ret'
)
ROUTER = (
    's1 7 1 cap0 val >0 <0 "path" mget "/a" xeq ?14 '
    '"B" >3 j17 "A" >3 j17 '
    'map "status" 200 set "body" <3 set ret'
)
JOIN_PAGE = (
    's1 lst 1 psh 2 psh 3 psh "-" join >3 '
    'map "status" 200 set "body" <3 set ret'
)


def page(source: str) -> bytes:
    return compile_nxs_package(with_checksum(source), registry_path=REG)


def req(path="/", query=None):
    return {"method": "GET", "path": path, "query": query or {}}


class NxWebTests(unittest.TestCase):
    def test_greeting_escapes_user_input(self):
        status, body, _ = run_page(page(GREETING), req(query={"name": "<script>"}))
        self.assertEqual(200, status)
        self.assertEqual("<h1>Hello, &lt;script&gt;!</h1>", body)

    def test_greeting_default_name(self):
        status, body, _ = run_page(page(GREETING), req())
        self.assertEqual(200, status)
        self.assertEqual("<h1>Hello, guest!</h1>", body)

    def test_router(self):
        pkg = page(ROUTER)
        self.assertEqual("A", run_page(pkg, req(path="/a"))[1])
        self.assertEqual("B", run_page(pkg, req(path="/other"))[1])

    def test_join_page(self):
        status, body, _ = run_page(page(JOIN_PAGE), req())
        self.assertEqual((200, "1-2-3"), (status, body))

    def test_literals_rejected_in_cxb1_mode(self):
        with self.assertRaises(NxError):
            compile_nxs(with_checksum('s1 "x" ret'))

    def test_response_validation(self):
        self.assertEqual(500, validate_response({"status": 99, "body": "x"})[0])
        self.assertEqual(500, validate_response({"status": 200, "body": 5})[0])
        self.assertEqual(
            500,
            validate_response(
                {"status": 200, "body": "x", "type": "text/html\r\nX-Evil: 1"}
            )[0],
        )
        self.assertEqual(
            (200, "ok", "text/plain"),
            validate_response({"status": 200, "body": "ok", "type": "text/plain"}),
        )


if __name__ == "__main__":
    unittest.main()
