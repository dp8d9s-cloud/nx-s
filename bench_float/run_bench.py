#!/usr/bin/env python3
"""Fair A/B runner for the float bench.

Methodology (identical for both sides, mirroring bench_text):
- Each bench binary internally performs REPS=400 reps of the
  200,000-iteration sqrt-sum kernel. The NX-S binary's main loop
  is nxc's --runs mode (arena reset between calls); the Blood
  binary accumulates in its own main.
- Timing is EXTERNAL wall clock (perf_counter around the whole
  process) divided by REPS -> ms/rep. Process startup is included
  for both sides equally (~0.34 s of work per run vs ~1 ms
  startup, so the bias is ~0.3% and symmetric). NOTE: Round 17's
  float numbers used the NX-S in-process ns/call figure against
  Blood's external timing; this harness uses external timing for
  BOTH sides, so absolute values differ slightly from Round 17.
- One warmup run per binary, then ROUNDS interleaved rounds
  (round-robin across sides), median of per-rep times wins.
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
REPS = 400
ROUNDS = 9


def time_proc(path):
    t0 = time.perf_counter()
    r = subprocess.run([path], capture_output=True, text=True)
    dt = time.perf_counter() - t0
    assert r.returncode == 0, (path, r.returncode, r.stderr[:200])
    return dt / REPS, r.stderr.strip()  # seconds per rep


def main():
    sides = [
        ("NX-S (gcc -O3)", os.path.join(BIN, "float_nxs"), True),
        ("NX-S (gcc -O3 -march=native)",
         os.path.join(BIN, "float_nxs_native"), False),
        ("Blood (build --release)", os.path.join(BIN, "float_blood"),
         False),
    ]
    raw = {name: [] for name, _, _ in sides}
    for name, path, _ in sides:
        time_proc(path)  # warmup
    for rnd in range(ROUNDS):
        for name, path, internal in sides:
            sec, err = time_proc(path)
            raw[name].append(sec * 1000.0)  # ms/rep
            if internal and rnd == 0:
                print(f"  (reference) NX-S in-process stderr: {err}")
    results = {}
    for name, _, _ in sides:
        med = statistics.median(raw[name])
        results[name] = med
        print(f"{name}: median {med:.3f} ms/rep  "
              f"raw {['%.3f' % v for v in raw[name]]}")
    nxs = results["NX-S (gcc -O3)"]
    blood = results["Blood (build --release)"]
    if nxs < blood:
        print(f"WINNER: NX-S by {blood / nxs:.3f}x")
    elif blood < nxs:
        print(f"WINNER: Blood by {nxs / blood:.3f}x")
    else:
        print("WINNER: tie")
    return 0


if __name__ == "__main__":
    sys.exit(main())
