# NX-S — a programming language for AI authors

NX-S is a stack-based programming language designed to be written
by AI, not read by humans. It optimizes for generation cost
(output tokens), static verifiability, and fail-closed safety.

- Static stack-depth checking at compile time
- Capability-based host access (allowlist + typed arguments)
- Three runtimes: Python reference VM, JavaScript, AOT-to-C
- Differential fuzzer across runtimes (0 disagreements / 900)
- Beats a native-compiled baseline (Blood) on generation tokens
  (~1/2), int speed (5.4 vs 6.0 ns/iter) and text building
  (11.2 vs 12.0 us/rep); 9 wins, 0 losses, 2 draws overall

## Measured evidence (2026-12-31, vs Blood 0.0.25, native-compiled)

Generation tokens — same model, same tasks, cl100k tokenizer:

- New-feature tasks (switch, exceptions, regex, JSON, floats,
  function values): **NX-S 134 vs Blood 618 (−78%)**
- Basic tasks: **NX-S 606 vs Blood 1,152**

Execution speed — NX-S AOT-compiled to C, same-session medians:

- Integer loop: **5.42 vs 6.03 ns/iter** (NX-S wins)
- Text building: **11.2 vs 12.0 µs/rep** (NX-S wins)
- Float: even

Footprint:

- Binary size: **16,160 B vs 126,856 B**
- Build time: **0.08 s vs 2.62 s**

Head-to-head total: **9 wins, 2 draws, 0 losses** for NX-S.
Full data: [BENCH_BLOOD2_20261231.md](BENCH_BLOOD2_20261231.md),
[BENCH_GEN_20261231.md](BENCH_GEN_20261231.md),
[BENCH_SPEED_20261231.md](BENCH_SPEED_20261231.md)

Test suite: **489 tests passing** (26 skipped).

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
