#!/usr/bin/env python3
"""bench_all — rebuild and run every preserved NX-S bench from
workspace sources, print one summary, and append a row to
BENCH_HISTORY.csv (roadmap R7).

Benches (all sources preserved in the workspace; nothing is
read from /tmp):
  int    bench_speed/   build.py + run_bench.py   (ns/iter)
  float  bench_float/   build.py + verify.py + run_bench.py (ms/rep)
  text   bench_text/    build.py + verify.py + run_bench.py (us/rep)
  tokens bench_tokens/  count_tokens.py over the fixed corpus
         (cl100k counts of archived texts — NOT live LLM
         generation; see bench_tokens/README.md)

Usage:
  python3 bench_all/bench_all.py [--no-build]

--no-build reuses existing binaries. Each speed runner uses
its own documented round count (9 interleaved rounds).
Every speed bench uses the same methodology: external wall
clock, warmup, interleaved rounds, median (see each bench's
README / runner docstring).
"""
import argparse
import csv
import datetime
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
HISTORY = os.path.join(HERE, "BENCH_HISTORY.csv")
BENC = os.path.join(ROOT, "bench-venv", "bin", "python")


def run(cmd, cwd, label):
    print(f"=== {label}: {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-2000:])
        raise SystemExit(f"{label} failed with {r.returncode}")
    return r.stdout


def med(out, label):
    m = re.search(re.escape(label) + r": median ([\d.]+)", out)
    return float(m.group(1)) if m else None


def bench_speeds(name, sub, build=True, rounds=None):
    d = os.path.join(ROOT, sub)
    if build:
        run([sys.executable, "build.py"], d, f"{name} build")
    if sub != "bench_speed":
        run([sys.executable, "verify.py"], d, f"{name} verify")
    cmd = [sys.executable, "run_bench.py"]
    out = run(cmd, d, f"{name} run")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-build", action="store_true")
    args = ap.parse_args()
    build = not args.no_build

    out_int = bench_speeds("int", "bench_speed", build)
    out_float = bench_speeds("float", "bench_float", build)
    out_text = bench_speeds("text", "bench_text", build)

    tok_out = run([BENC, "count_tokens.py"],
                  os.path.join(ROOT, "bench_tokens"), "tokens")
    tok = dict(re.findall(r"^(\S+)\s+bytes=\s*\d+ tokens\(cl100k\)=\s*(\d+)",
                          tok_out, re.M))
    tok = {k: int(v) for k, v in tok.items()}

    row = {
        "date": datetime.date.today().isoformat(),
        "int_nxs_ns": med(out_int, "NX-S (gcc -O3)"),
        "int_blood_ns": med(out_int, "Blood (build --release)"),
        "float_nxs_ms": med(out_float, "NX-S (gcc -O3)"),
        "float_nxs_native_ms": med(out_float,
                                   "NX-S (gcc -O3 -march=native)"),
        "float_blood_ms": med(out_float, "Blood (build --release)"),
        "text_nxs_us": med(out_text, "NX-S (gcc -O3)"),
        "text_blood_us": med(out_text, "Blood (build --release)"),
        "tok_py_extract": tok.get("py_extract.py"),
        "tok_nxs_shorthand": tok.get("nxs_shorthand.nxs"),
        "tok_py_sum": tok.get("py_sum.py"),
        "tok_nxs_sum": tok.get("nxs_mvals_sum.nxs"),
    }
    print()
    print("=== bench_all summary ===")
    for k, v in row.items():
        print(f"  {k}: {v}")
    new = not os.path.exists(HISTORY)
    with open(HISTORY, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new:
            w.writeheader()
        w.writerow(row)
    print(f"appended to {HISTORY}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
