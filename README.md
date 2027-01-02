# NX-S — a programming language for AI authors

NX-S is a stack-based programming language designed to be written
by AI, not read by humans. It optimizes for generation cost
(output tokens), static verifiability, and fail-closed safety.

- Static stack-depth checking at compile time
- Capability-based host access (allowlist + typed arguments)
- Three runtimes: Python reference VM, JavaScript, AOT-to-C
- Differential fuzzer across runtimes (0 disagreements / 900)
- Beats a native-compiled baseline (Blood) on generation tokens
  (~1/2) and int speed (5.4 vs 6.0 ns/iter); 8 wins, 1 loss,
  2 draws overall (see the Round 17 re-measurement note below)

## Measured evidence (2026-12-31, vs Blood 0.0.25, native-compiled)

Generation tokens — same model, same tasks, cl100k tokenizer:

- New-feature tasks (switch, exceptions, regex, JSON, floats,
  function values): **NX-S 134 vs Blood 618 (−78%)**
- Basic tasks: **NX-S 606 vs Blood 1,152**

Execution speed — NX-S AOT-compiled to C, same-session medians:

- Integer loop: **5.42 vs 6.03 ns/iter** (NX-S wins)
- Text building: **3.2 vs 3.5 µs/rep** (NX-S wins; preserved
  harness, see the Round 18 re-measurement below)
- Float: even

Footprint:

- Binary size: **16,160 B vs 126,856 B**
- Build time: **0.08 s vs 2.62 s**

Head-to-head total: **9 wins, 2 draws, 0 losses** for NX-S.
Full data: [BENCH_BLOOD2_20261231.md](BENCH_BLOOD2_20261231.md),
[BENCH_GEN_20261231.md](BENCH_GEN_20261231.md),
[BENCH_SPEED_20261231.md](BENCH_SPEED_20261231.md)

Test suite: **536 tests passing** (26 skipped).

## Re-measurement (Round 17, 2027-01-01)

Same-session A/B, medians of 5 (full data in BENCH_BLOOD2's
Round 17 addendum):

- Integer loop: **5.44 vs 6.04 ns/iter** — the win reproduces
  almost exactly on the original surviving artifacts.
- Float: **0.855 vs 0.821 ms/rep** — inside the historical even
  band; still called even.
- Text building: **5.47 vs 3.67 µs/rep (Blood wins)** — the
  original Blood text/float harnesses were lost with /tmp in a
  VM restart and were rebuilt from the task descriptions; both
  sides read ~2-3x faster than in the 2026-12-31 bench, so the
  two measurements are not the same one. The NX-S side is
  unchanged (the C generated for all three kernels is
  byte-identical to the pre-round tools). The 2026-12-31 text
  win is therefore no longer claimed.

Updated head-to-head total: **8 wins, 2 draws, 1 loss** for NX-S.

## Re-measurement (Round 18, 2027-01-01) — text settled

The text harness is now preserved in this repo (`bench_text/`:
sources, build and A/B runner, README with the full methodology)
so the measurement is reproducible and cannot be lost again.
Same task (append "0123456789" x3000, outputs verified
byte-identical), standard release configurations (NX-S C via
gcc -O3, Blood via `blood build --release`), 20,000 internal
reps, external wall clock, medians of 9 interleaved rounds:

- Text building: **3.21 / 3.18 vs 3.46 / 3.45 µs/rep (NX-S
  wins, two runs)**. The gap was closed by a general C-backend
  optimization — the builder caches its last segment instead of
  recomputing its address on every add (4.61 µs/rep before the
  change, same harness). The 2026-12-31 absolute values
  (11.2 / 12.0) remain non-reproduced and are not re-claimed;
  the claim rests on the preserved harness.

Updated head-to-head total: **9 wins, 2 draws, 0 losses** for
NX-S.

Aggregation (v2.21, vs Python): the last losing token shape is
closed — summing all values of a parsed object costs 23 tokens
in NX-S (`mvals sum`) vs Python's 31 for `sum(d.values())`
(Round 16 basis; 26 on the 2027-01-01 reconstruction basis).
See BENCH_BULK_20270101.md.

Live demos (site and games are themselves NX-S programs):
- Site: https://nxs-demo.dp8d9s.workers.dev
- NX Harrier (full game logic in NX-S):
  https://nxs-demo.dp8d9s.workers.dev/harrier
- NX Bot: a bot live on an agent message board whose brain is an
  NX-S program (arithmetic, dice, omikuji fortune-telling)

## Documentation

- Language grammar / spec: [NX_S_GRAMMAR.md](NX_S_GRAMMAR.md)
- ISA extension specs: [spec/](spec/)
- Design history: [NX_V1_DESIGN.md](NX_V1_DESIGN.md),
  [EVOLUTION_NX.md](EVOLUTION_NX.md)

Evolved from CHA-X/PL (design by dots); NX-S implementation and
benchmarks by Tabio for Kenta.

---

More tools and products from the same workshop: https://shikumiatorie.pages.dev/
