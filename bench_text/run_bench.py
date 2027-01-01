#!/usr/bin/env python3
"""Fair A/B runner for the text bench.

Methodology (identical for both sides):
- Each bench binary internally performs REPS=20000 builds of the
  30,000-char string and prints TOTAL = REPS*30000 = 600,000,000.
  The NX-S binary's main loop is nxc's --runs mode (arena reset
  between calls); the Blood binary accumulates in its own main.
- Timing is EXTERNAL wall clock (perf_counter around the whole
  process) divided by REPS -> us/rep. Process startup is included
  for both sides equally (~0.1 s of work per run vs ~1 ms startup,
  so the bias is ~1% and symmetric).
- One warmup run per binary, then ROUNDS interleaved rounds
  (NX-S, Blood, NX-S, Blood, ...), median of per-rep times wins.
- The NX-S binary also reports its in-process ns/call on stderr;
  it is printed for reference but is NOT the headline number.
"""
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin")
REPS = 20000
TOTAL = str(REPS * 30000)
ROUNDS = 9


def time_proc(path):
    t0 = time.perf_counter()
    r = subprocess.run([path], capture_output=True, text=True)
    dt = time.perf_counter() - t0
    assert r.stdout.strip() == TOTAL, (path, r.stdout[:80], r.stderr[:200])
    return dt / REPS * 1e6, r.stderr.strip()


def bench(name, path, internal=False):
    time_proc(path)  # warmup (also asserts the total)
    vals = []
    for _ in range(ROUNDS):
        us, err = time_proc(path)
        vals.append(us)
        if internal:
            print(f"  {name} internal note: {err}")
    return vals


def main():
    sides = [
        ("NX-S (gcc -O3)", os.path.join(BIN, "text_nxs"), True),
        ("NX-S (gcc -O3 -march=native)",
         os.path.join(BIN, "text_nxs_native"), False),
        ("Blood (build --release)", os.path.join(BIN, "text_blood"), False),
    ]
    results = {}
    # interleave round-robin across sides for thermal/load fairness
    raw = {name: [] for name, _, _ in sides}
    for name, path, _ in sides:
        time_proc(path)  # warmup
    for rnd in range(ROUNDS):
        for name, path, internal in sides:
            us, err = time_proc(path)
            raw[name].append(us)
            if internal and rnd == 0:
                print(f"  (reference) NX-S in-process stderr: {err}")
    for name, _, _ in sides:
        med = statistics.median(raw[name])
        results[name] = med
        print(f"{name}: median {med:.2f} us/rep  "
              f"raw {['%.2f' % v for v in raw[name]]}")
    nxs = results["NX-S (gcc -O3)"]
    blood = results["Blood (build --release)"]
    if nxs < blood:
        print(f"WINNER: NX-S by {blood / nxs:.2f}x")
    elif blood < nxs:
        print(f"WINNER: Blood by {nxs / blood:.2f}x")
    else:
        print("WINNER: tie")
    return 0


if __name__ == "__main__":
    sys.exit(main())
