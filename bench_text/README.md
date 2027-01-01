# Text bench — preserved harness (Round 18, 2027-01-01)

The NX-S vs Blood text-building bench, preserved in the workspace
so it can never be lost with /tmp again (the Round 11 harness was;
see BENCH_BLOOD2_20261231.md addenda for Rounds 11/17/18).

## Task definition

Build a 30,000-char string by appending the 10-char chunk
`"0123456789"` **3,000 times**, then take its length. Per-rep
result: 30000 on both sides. Both sides' built strings are
verified byte-identical (sha256) by `verify.py`.

- NX-S side (`src/text.nxs`): TEXT BUILDER (`bnew`/`badd`/`bfin`,
  the segmented rope builder) in a counted loop, `tlen` at the end.
  This is the same source that produced the Round 11 win.
- Blood side (`src/main.blood`): mutable `str.push` in a counted
  loop, `std.text.len` at the end — Blood's natural idiom.

## Methodology (identical for both sides)

- Repetitions: each bench binary internally performs **20,000**
  reps and prints the accumulated total **600,000,000**
  (NX-S: nxc's `--runs` mode, arena reset between calls;
  Blood: its own `main` loop).
- Timing: **external wall clock** around the whole process,
  divided by 20,000 -> us/rep. Startup is included for both sides
  equally (~0.1 s of work per run vs ~1 ms startup, ~1% and
  symmetric). The NX-S binary's in-process ns/call (stderr) is
  printed by `run_bench.py` for reference only.
- One warmup run per binary, then **9 interleaved rounds**
  (NX-S, NX-S-native, Blood, ...), headline = **median** of the
  per-rep times.
- Builds: NX-S via `tools/nxc.py` -> **gcc -O3 -fwrapv** (the
  documented C AOT convention; a `-march=native` variant is built
  and reported as a secondary data point). Blood via
  **blood build --release** (0.0.25, its standard release mode).

## Reproduce

```
python3 build.py     # builds bin/ (NX-S C + Blood native)
python3 verify.py    # string identity + totals
python3 run_bench.py # interleaved A/B, medians
```

## Results (2027-01-01, this VM, medians of 9 interleaved rounds)

| side | run 1 | run 2 |
|---|---|---|
| NX-S (gcc -O3) | **3.21 us/rep** | **3.18 us/rep** |
| NX-S (gcc -O3 -march=native) | 4.22 | 4.23 |
| Blood (build --release) | 3.46 | 3.45 |

NX-S wins the standard-configuration comparison by ~1.08-1.09x.
(In-process reference for NX-S: ~3.09-3.13 us/rep.)

Before the Round 18 codegen change, the same preserved harness
measured NX-S 4.61 vs Blood 3.38 us/rep (Blood 1.36x). The change
is a general nxc optimization, not a bench trick: the C builder
now caches its last segment (a `bs{k}` local for escape-promoted
builders in the typed emitter, and an `NxBuilder.last` field for
the runtime `nx_builder_add`), so an add no longer recomputes
`&tail->segs[tail->n - 1]` — pointer load, 24-byte stride address
chain, and field reloads — on every call. Diagnosis that led
there: at 3,000 adds the add path was ~78% of the rep cost
(3,716 of 4,787 ns in-process) and the finish ~22% (~1,071 ns);
300 adds of a 100-char chunk (same bytes, same finish) cost only
966 ns, proving the finish was not the bottleneck.

Note on `-march=native` reading slower than plain `-O3` here:
observed consistently on this VM (code-layout sensitivity of the
tight loop); the headline comparison uses each side's standard
release configuration, which is the like-for-like basis.
