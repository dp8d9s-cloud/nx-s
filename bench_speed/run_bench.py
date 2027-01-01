#!/usr/bin/env python3
"""Fair A/B runner for the integer bench.

Kernel: acc = (acc + i*3) % 1,000,000,007 for i = 1..2,000,000;
per-rep result 2,958,000. Each bench binary performs REPS=20
reps and prints TOTAL = 59,160,000 (NX-S: nxc --runs mode sums
the int results; Blood: its own main accumulates).

Methodology (identical for both sides, mirroring bench_text):
external wall clock around the whole process divided by the
total iteration count (20 x 2,000,000 = 40,000,000) -> ns/iter.
Process startup is included for both sides equally (~0.24 s of
work per run vs ~1 ms startup, ~0.4% and symmetric). One warmup
run per binary, then ROUNDS interleaved rounds (round-robin),
median wins. The NX-S binary's in-process ns/call is printed for
reference only.
"""
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin")
REPS = 20
ITERS = REPS * 2_000_000
TOTAL = "59160000"
ROUNDS = 9


def time_proc(path):
    t0 = time.perf_counter()
    r = subprocess.run([path], capture_output=True, text=True)
    dt = time.perf_counter() - t0
    assert r.stdout.strip() == TOTAL, (path, r.stdout[:80],
                                       r.stderr[:200])
    return dt / ITERS * 1e9, r.stderr.strip()  # ns/iter


def main():
    sides = [
        ("NX-S (gcc -O3)", os.path.join(BIN, "int_nxs"), True),
        ("NX-S (gcc -O3 -march=native)",
         os.path.join(BIN, "int_nxs_native"), False),
        ("Blood (build --release)", os.path.join(BIN, "int_blood"),
         False),
    ]
    raw = {name: [] for name, _, _ in sides}
    for name, path, _ in sides:
        time_proc(path)  # warmup (also asserts the total)
    for rnd in range(ROUNDS):
        for name, path, internal in sides:
            ns, err = time_proc(path)
            raw[name].append(ns)
            if internal and rnd == 0:
                print(f"  (reference) NX-S in-process stderr: {err}")
    results = {}
    for name, _, _ in sides:
        med = statistics.median(raw[name])
        results[name] = med
        print(f"{name}: median {med:.2f} ns/iter  "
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
