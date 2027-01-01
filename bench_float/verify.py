#!/usr/bin/env python3
"""Verify both sides compute the IDENTICAL per-rep float sum.

The kernel is sum_{i=1}^{200000} sqrt(double(i)) accumulated in
order with IEEE double arithmetic — deterministic and
bit-identical across implementations. Expected value:
59628702.799 (the reference recorded since the float bench was
first run; NX-S renders it via fstr, which trims to 6 decimals).

Checks:
- NX-S one-shot prints exactly "59628702.799".
- Blood one-shot parses to the same value within 1e-3 (its
  std.text.show rendering may carry more digits).
- The bench binaries agree: Blood's accumulated total over
  REPS reps equals REPS * 59628702.799 within accumulation
  tolerance, and the NX-S runs-mode binary still prints the
  per-rep string (its fn0 returns text).
"""
import os
import subprocess
import sys

BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin")
EXPECTED = 59628702.799
REPS = 400


def get(name):
    r = subprocess.run([os.path.join(BIN, name)],
                       capture_output=True, text=True)
    assert r.returncode == 0, (name, r.returncode, r.stderr[:200])
    return r.stdout.strip()


def main():
    ok = True
    nxs = get("verify_float_nxs")
    match = nxs == "59628702.799"
    ok &= match
    print(f"verify_float_nxs: {nxs!r} expected '59628702.799' "
          f"identical={match}")

    blood = get("verify_float_blood")
    try:
        bval = float(blood)
        bmatch = abs(bval - EXPECTED) < 1e-3
    except ValueError:
        bval, bmatch = float("nan"), False
    ok &= bmatch
    print(f"verify_float_blood: {blood!r} parsed={bval} "
          f"expected {EXPECTED} match={bmatch}")

    total = get("float_blood")
    try:
        tval = float(total)
        tmatch = abs(tval - REPS * EXPECTED) < 0.05 * REPS / 400
    except ValueError:
        tmatch = False
    ok &= tmatch
    print(f"float_blood total over {REPS} reps: {total!r} "
          f"expected ~{REPS * EXPECTED} match={tmatch}")

    nxs_bench = get("float_nxs")
    nmatch = nxs_bench == "59628702.799"
    ok &= nmatch
    print(f"float_nxs (runs mode) last result: {nxs_bench!r} "
          f"match={nmatch}")
    print("FLOAT RESULT IDENTITY:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
