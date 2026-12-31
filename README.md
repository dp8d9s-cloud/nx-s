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

Live demos (site and games are themselves NX-S programs):
- Site: https://nxs-demo.dp8d9s.workers.dev
- NX Harrier (full game logic in NX-S):
  https://nxs-demo.dp8d9s.workers.dev/harrier

Evolved from CHA-X/PL (design by dots); NX-S implementation and
benchmarks by Tabio for Kenta.
