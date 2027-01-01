# Float bench — preserved harness (Round 19, 2027-01-01)

The NX-S vs Blood floating-point bench, preserved in the
workspace (the Round 17 float harness lived in /tmp and had to
be rebuilt from the task description; this one cannot be lost).

## Task definition

Per rep: `acc = sum_{i=1}^{200000} sqrt(double(i))`, accumulated
in order with IEEE double arithmetic. The result is
deterministic and bit-identical across implementations:
59628702.799 (NX-S fstr rendering; Blood's std.text.show prints
the same double as 59628702.79899978). `verify.py` checks the
one-shot results on both sides and the accumulated bench
totals.

- NX-S side (`src/float.nxs`): the original kernel — counted
  loop, `i2f`, `fsqrt`, `f+`, `fstr` at the end.
- Blood side (`src/main.blood`): `std.f64.sqrt(std.u64.to_f64(i))`
  in a while loop, 400 internal reps in its own main.

## Methodology (identical for both sides)

- Repetitions: each bench binary internally performs
  **400 reps**. NX-S: nxc's `--runs` mode (arena reset between
  calls); Blood: its own `main` loop.
- Timing: **external wall clock** around the whole process,
  divided by 400 -> ms/rep. Startup is included for both sides
  equally (~0.34 s of work per run vs ~1 ms startup, ~0.3% and
  symmetric). NOTE: Round 17's float line paired the NX-S
  in-process ns/call figure with Blood's external timing; this
  harness uses external timing for BOTH sides, so absolute
  values are not directly comparable to Round 17's.
- One warmup run per binary, then **9 interleaved rounds**
  (round-robin), headline = **median**.
- Builds: NX-S via `tools/nxc.py` -> **gcc -O3 -fwrapv** (the
  documented C AOT convention; a `-march=native` variant is
  built and reported as a secondary data point). Blood via
  **blood build --release** (0.0.25, its standard release mode).

## Reproduce

```
python3 build.py     # builds bin/ (NX-S C + Blood native)
python3 verify.py    # result identity (59628702.799)
python3 run_bench.py # interleaved A/B, medians
```

## Results (2027-01-01, this VM, medians of 9 interleaved rounds)

External medians drifted with VM load during the round
(Blood's stayed flat at 0.82); the full set of readings:

| run | NX-S (gcc -O3) | NX-S (native) | Blood (release) |
|---|---|---|---|
| baseline (pre-Round-19 nxc) | 0.858 | 0.838 | 0.824 |
| after sqrt-check elision #1 | 0.893 | 0.858 | 0.821 |
| after sqrt-check elision #2 | 0.872 | 0.856 | 0.820 |
| bench_all run | 0.896 | 0.854 | 0.833 |

Controlled same-moment variant experiment (in-process ns/call,
7 runs each, back-to-back — the least load-sensitive basis):
elision vs check under `-march=native`: 822.9 vs 840.2 us/rep
(the elision is worth ~2% there); under plain -O3 the two are
indistinguishable (845.0 vs 847.5). Adding
`__attribute__((noreturn))` to nx_trap changed nothing
measurable and was not adopted.

Diagnosis of the residual gap: Blood's compiler unrolls its
loop 8x (visible in its disassembly: 8 interleaved
convert/sqrt/add chains per pass); GCC does not unroll the
goto-shaped NX-S loop at -O3. With `-funroll-loops` added
diagnostically, NX-S reads ~821 us/rep in-process — parity —
but adopting a bench-specific compiler flag would move the
documented build convention, so it was NOT adopted.

Verdict: the Round 19 float-sign analysis (sqrt domain-check
elision where the operand is provably not < 0) is a real,
general improvement and the result is bit-identical, but the
float axis vs Blood is **still even, not flipped**, under the
standard configuration. See the Round 19 addendum in
BENCH_BLOOD2_20261231.md.
