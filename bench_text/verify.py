#!/usr/bin/env python3
"""Verify both sides build the IDENTICAL 30,000-char string.

Runs the one-shot verify binaries (each builds the string once and
writes it to stdout with no trailing newline added by the program
under test) and compares sha256 against the expected pattern.
"""
import hashlib
import subprocess
import sys
import os

BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin")
EXPECTED = ("0123456789" * 3000).encode()
EXP_SHA = hashlib.sha256(EXPECTED).hexdigest()


def get(name):
    r = subprocess.run([os.path.join(BIN, name)], capture_output=True)
    assert r.returncode == 0, (name, r.returncode, r.stderr[:200])
    return r.stdout


def main():
    ok = True
    for name in ("verify_text_nxs", "verify_text_blood"):
        out = get(name)
        if name == "verify_text_nxs" and out.endswith(b"\n"):
            out = out[:-1]  # nxc's result printer appends one newline
        sha = hashlib.sha256(out).hexdigest()
        match = out == EXPECTED
        ok &= match
        print(f"{name}: {len(out)} bytes sha256={sha[:16]}... "
              f"expected {EXP_SHA[:16]}... identical={match}")
    print("STRING IDENTITY:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
