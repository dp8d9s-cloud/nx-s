"""NX Web host (v2.2 extension prototype).

Architecture: the web is a capability, not a language feature. A page is a
CXP1 package whose program calls HOST_REQUEST (namespace 7, action 1),
unwraps the request map with RESULT_VALUE, and returns a response map
{"status": int, "body": token, "type": optional token}. The host holds
the socket; the program holds no authority beyond that one read-only
capability.

Hardening (fail-closed):
- VM step budget bounds every request (no infinite loops).
- Response is validated: status must be int 100..599, body must be a
  token of at most 65536 UTF-8 bytes, content type must match a strict
  pattern (no CRLF / header injection). Any violation -> generic 500.
- VM traps -> 400 with a short sanitized reason (Round 22: the trap
  message with pc / opcode diagnostics stripped, at most 80 chars;
  no stack or register contents). Host internal errors -> generic
  500.
- The host serves nothing from the filesystem.
- User input reaches HTML only if the program escapes it (TOK_ESCAPE_HTML).
"""
from __future__ import annotations

import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXText, ChaXVmTrap

HOST_REQUEST = (7, 1)
HOST_RANDOM = (7, 2)
HOST_TIME = (7, 3)
MAX_BODY_BYTES = 65536
_TYPE_RE = re.compile(
    r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+"
    r"(;\s*charset=[A-Za-z0-9_-]+)?$"
)
_DEFAULT_TYPE = "text/html; charset=utf-8"
_ERROR = (500, "internal error", "text/plain; charset=utf-8")


def _trap_response(trap: ChaXVmTrap) -> tuple[int, str, str]:
    """Round 22: a program trap (usually bad input) is a 400 with a
    short reason. Only the trap's headline is surfaced — the
    `at pc=N` position and `[op=NAME]` diagnostic suffix are
    stripped, whitespace is collapsed, and the text is capped."""
    msg = str(trap)
    msg = re.sub(r"\s*\[op=[^\]]*\]", "", msg)
    msg = re.sub(r"\s+at pc=\d+", "", msg)
    msg = " ".join(msg.split())[:80] or "program trap"
    return 400, f"bad request: {msg}", "text/plain; charset=utf-8"


class HostAdapter:
    """Serves the current request map to the program under test."""

    def __init__(self) -> None:
        self.request: dict = {}

    def call(self, namespace: int, action: int, args: tuple) -> CapabilityResult:
        if (namespace, action) == HOST_REQUEST:
            value = dict(self.request)
        elif (namespace, action) == HOST_RANDOM:
            value = int.from_bytes(os.urandom(8), "little") & 0x7FFFFFFFFFFFFFFF
        elif (namespace, action) == HOST_TIME:
            value = int(time.time())
        else:
            raise ChaXVmTrap("capability not authorized")
        return CapabilityResult(
            0,
            value=value,
            confidence=255,
            namespace=namespace,
            action=action,
        )


def validate_response(value: object) -> tuple[int, str, str]:
    if not isinstance(value, dict):
        return _ERROR
    status = value.get("status", 200)
    if not isinstance(status, int) or not 100 <= status <= 599:
        return _ERROR
    body = value.get("body")
    if not isinstance(body, str) or len(body.encode("utf-8", "replace")) > MAX_BODY_BYTES:
        return _ERROR
    ctype = value.get("type", _DEFAULT_TYPE)
    if not isinstance(ctype, str) or not _TYPE_RE.match(ctype):
        return _ERROR
    return status, body, ctype


def run_page(package_bytes: bytes, request: dict) -> tuple[int, str, str]:
    adapter = HostAdapter()
    # Paths and query values are TEXT (arbitrary user input), never TOKEN.
    adapter.request = {
        "method": request.get("method", "GET"),
        "path": ChaXText(request.get("path", "/")),
        "query": {
            key: ChaXText(value)
            for key, value in request.get("query", {}).items()
        },
    }
    vm = ChaXReferenceVm(
        capability_adapter=adapter,
        allowed_capabilities={HOST_REQUEST, HOST_RANDOM, HOST_TIME},
        max_steps=50000,
    )
    try:
        result = vm.execute_package_bytes(package_bytes)
    except ChaXVmTrap as trap:
        return _trap_response(trap)
    except Exception:
        return _ERROR
    return validate_response(result.return_value)


def make_handler(package_bytes: bytes):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _handle(self) -> None:
            parts = urlsplit(self.path)
            query = {
                key: values[0]
                for key, values in parse_qs(parts.query).items()
            }
            request = {
                "method": self.command,
                "path": parts.path[:2048],
                "query": query,
            }
            status, body, ctype = run_page(package_bytes, request)
            payload = body.encode("utf-8", "replace")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        do_GET = _handle
        do_POST = _handle
        do_HEAD = _handle

        def log_message(self, *args) -> None:
            pass

    return Handler


def serve(package_bytes: bytes, host: str = "127.0.0.1", port: int = 8765):
    server = ThreadingHTTPServer((host, port), make_handler(package_bytes))
    print(f"nxweb serving on http://{host}:{port}")
    server.serve_forever()
