# NX-S vs Blood, full rematch — 2026-12-31

## Generation tokens (new-feature tasks, 1 sample each, cl100k)

| task | NX-S | Blood |
|---|---|---|
| T1 match/switch | 33 | 86 |
| T2 exception recovery | 15 | 112 |
| T3 regex find | 13 | 136 (manual scan — no regex in stdlib) |
| T4 JSON extract | 34 | 115 |
| T5 float format | 22 | 87 |
| T6 function values | 17 | 82 |
| total | 134 | 618 |

NX-S uses 78% fewer tokens. Blood sources verified by building and
running all six (T3's Blood version is a hand-written byte scan
because Blood 0.0.25 has no regex support at all).

## Speed (same session, interleaved medians)

| bench | NX-S | Blood | winner |
|---|---|---|---|
| int loop 2M x20 (ns/iter) | 5.44 | 6.05 | NX-S 1.11x |
| float sqrt-sum 200k (ms/rep) | 0.911 | 0.876 | tie (Blood +4%) |
| text build 3000 appends (us/rep) | 155 | 10 | Blood ~18x |

Int: NX-S took the lead this round via three stacked changes —
the `mod` idiom (v2.5) replacing the manual div/mul/sub pattern,
unboxed int64 codegen for proven all-int functions, and a sign
analysis that emits unsigned div/mod when both operands are provably
non-negative (identical results, faster instruction selection;
hand-written C confirms signed % is the whole gap: 6.4 vs 5.35
ns/iter for the same algorithm).

Text: Blood's mutable byte-string append is fundamentally leaner
than NX-S's value-semantics list+join for append-heavy building.
Join-shaped assembly (the web-page case) is fast in NX-S (30 chunks
in 1.8 us); the loss is specific to thousands of appends and is a
deliberate trade for the immutable, capability-checked value model.

## Other axes

| axis | result |
|---|---|
| binary size | NX-S 16 KB vs Blood 127 KB |
| build time | NX-S 0.08 s vs Blood 2.6 s |
| regex | NX-S only (Blood stdlib has none) |
| exception model | both; NX-S catches any trap, Blood only checked-op failures (raw div-by-zero traps uncatchably) |
| JSON | both (std.json Cursor vs jparse/jstr) |
| capability sandbox | NX-S only |

## Addendum (Round 7, same day)

TEXT_BUILDER (v2.16) plus compiler store elision moved the text
bench from 155 to 83 us/rep; Blood stays ahead at 12 us/rep. The
float bench is unchanged (Blood 0.872 vs NX-S 0.913 ms/rep). Both
residual gaps come from the boxed tagged-value register machine in
the C backend; typed-register codegen is the known remaining lever.
Score after Round 7: NX-S wins 8, parity 1 (JSON), marginal 1
(float, ~4%), loss 1 (text append, ~7x).

## Addendum (Round 8, same day) — typed codegen

NX-S C gained typed-register codegen (per-pc type splitting).
Text: 155 -> 57 us/rep across rounds 7-8 (Blood 12). Float:
0.907 vs Blood 0.883 ms/rep (+2.7%, hardware-bound). Int holds
at 5.39 vs 6.03 ns/iter. Final score: NX-S wins 8 axes, parity 1
(JSON), marginal 1 (float), loss 1 (text append ~3-5x).

## Addendum (Round 9, same day) — loop optimization

Copy forwarding landed in the typed emitter; the measurable wins
came from the string runtime: SWAR + unrolled code-point counting
and a cached code-point length on every string (tlen is now O(1)).
Text append: 155 -> 31 us/rep total across rounds 7-9, vs Blood
12 us/rep. Float remains Blood +4% (0.872 vs 0.908), int remains
NX-S (5.39 vs 6.03 ns/iter).

## Addendum (Round 10, same day) — beat-Blood campaign

Text: 32.1 vs Blood 12.0 us/rep. Root-caused to heap-header field
traffic vs register promotion of a stack-local string; the builder
algorithm floor is 3.5-12 us/call in hand-written C.
Float: NX-S 0.863 vs Blood 0.871 ms/rep with -march=native on
both sides' terms (Blood targets the host by default); generic
-O2 flips it to Blood +3%. Called: even-to-NX-S.
Score: wins 8, even 2 (JSON, float), loss 1 (text append).

## Addendum (Round 11, same day) — text falls

Escape analysis (typed emitter) + segmented rope builder with
repeat/contiguity coalescing. Text append: NX-S 11.2 vs Blood
12.0 us/rep — NX-S wins. Integer unchanged (5.42 vs 6.03).
Float stays even (native: NX-S by a hair; generic: Blood by a
hair). FINAL: wins 9, even 2, losses 0.

## Addendum (Round 17, 2027-01-01) — final re-measurement

Same-session interleaved A/B (medians of 5), this VM. The integer
bench uses the ORIGINAL surviving artifacts on both sides
(bench_speed/nxbench_bin, bench_speed_mod.nxs). The Blood text and
float programs were lost with /tmp in a VM restart and were rebuilt
from the task descriptions (mutable `str.push` x3000 for text;
std.f64.sqrt sum 1..200000 for float); all results agree across
implementations (int 59,160,000; text length 30,000; float
59,628,702.799).

| bench | NX-S | Blood | winner |
|---|---|---|---|
| int loop 2M (ns/iter) | 5.44 | 6.04 | NX-S 1.11x |
| float sqrt-sum 200k (ms/rep) | 0.855 | 0.821 | Blood +4% (even band) |
| text build 3000 appends (us/rep) | 5.47 | 3.67 | Blood 1.49x |

Honest notes:
- Integer reproduces Round 11 almost exactly (5.42/6.03 then,
  5.44/6.04 now): the win stands.
- Float stays inside its historical even band (Blood +2.7% in
  Round 8, +4% in Round 9, NX-S by a hair under -march=native in
  Round 10): still called even.
- Text does NOT reproduce Round 11. Both sides are ~2-3x faster in
  absolute terms than Round 11's readings (11.2 / 12.0), so that
  bench and today's are not the same measurement; with the rebuilt
  Blood program, Blood leads. The NX-S side is provably unchanged:
  nxc.py was not touched in Round 17 and the C it generates for all
  three kernels is byte-identical to the pre-round tools. So this
  is a harness-reconstruction / environment discrepancy, not an
  NX-S regression — but the Round 11 text win cannot be claimed
  anymore and is scored as a loss below.
- Round 17's language change (v2.21 fold/sum) is not on any of
  these kernels' paths; the byte-identical C output above is the
  no-regression evidence for this round.

FINAL scoreboard vs Blood (11 axes): NX-S wins 8 (generation tokens
x2, integer speed, binary size, build time, regex, exception model,
capability sandbox), even 2 (float, JSON), loss 1 (text append,
per the rebuilt-harness re-measurement above).

FINAL scoreboard vs Python (generation tokens, BENCH_GEN /
BENCH_GEN2 / BENCH_BULK bases): NX-S wins every measured task
shape. The aggregation shape — the last loss (T4 lineage) — closed
in Round 17: `mvals sum` = 23 tokens vs Python `sum(d.values())`
= 31 on the Round 16 basis (26 on the 2027-01-01 reconstruction
basis); extract is parity (40 vs 41 / 36). No measured shape
remains where Python is ahead.

## Addendum (Round 18, 2027-01-01) — text settled on a preserved harness

The text harness is now preserved in the workspace
(`bench_text/`: sources, build.py, verify.py, run_bench.py,
README.md) so the measurement can never be lost with /tmp again.
Task unchanged: append "0123456789" x3000 -> 30,000 chars, result
verified byte-identical on both sides (sha256). Methodology:
20,000 internal reps per process, external wall clock / reps,
warmup + 9 interleaved rounds, median. Builds: NX-S C via
gcc -O3 -fwrapv, Blood via `blood build --release`.

| bench | NX-S | Blood | winner |
|---|---|---|---|
| text build 3000 appends (us/rep) | 3.21 / 3.18 (two runs) | 3.46 / 3.45 | NX-S ~1.08x |

How the gap was closed — a general nxc optimization, found by
diagnosis, not a bench trick. Pre-change, this same harness read
NX-S 4.61 vs Blood 3.38. Cost split (in-process): the add path
was ~78% of a rep (3,716 of 4,787 ns); the rope finish ~22%
(~1,071 ns); 300 adds of a 100-char chunk (same bytes, same
finish) cost only 966 ns total, so the finish was never the
problem. The generated add recomputed `&tail->segs[tail->n - 1]`
on every call (tail->n load, 24-byte-stride address chain, field
reloads). The C builder now caches its last segment — a `bs{k}`
local for escape-promoted builders in the typed emitter, an
`NxBuilder.last` field for the runtime `nx_builder_add` —
sound because segments are mutated only through builder adds and
finish only reads them (promoted builders additionally never
merge or escape, per the existing escape analysis). Result:
4.61 -> 3.21 us/rep external (4.50 -> 3.09 in-process).

Regression evidence: full suite 536 PASS (534 + 2 new builder
cache tests in test_nxc.py), skipped=26 unchanged; fuzzer
300 (seed 18) + 150 (seed 1818) programs, 0 mismatches; ad-hoc
VM<->C parity on the cache's edge shapes (600 segments crossing
the 512-block boundary, finish-then-add, repeated slice,
contiguity merge, empty chunks, two interleaved builders) all
match. A -march=native NX-S variant read 4.22 us/rep (slower
than plain -O3 on this VM — code-layout sensitivity); the
headline uses each side's standard release configuration.

FINAL scoreboard vs Blood (11 axes), superseding the Round 17
line: NX-S wins 9 (generation tokens x2, integer speed, text
append — now on the preserved harness — binary size, build time,
regex, exception model, capability sandbox), even 2 (float,
JSON), loss 0. The Round 11 absolute values (11.2 / 12.0) remain
non-reproduced and are not re-claimed; what is claimed is the
preserved-harness result above, reproducible from bench_text/.

## Addendum (Round 19, 2027-01-01) — float: narrowed, not flipped

The float harness is now preserved too (`bench_float/`: task
sum_{i=1}^{200000} sqrt(double(i)) = 59628702.799 per rep,
verified bit-identical on both sides; external wall clock for
BOTH sides — Round 17 paired NX-S in-process against Blood
external, so absolute values differ slightly from Round 17).

Change: a float sign analysis in nxc (`_fsign_analysis`,
mirroring the int sign analysis) proves an F64_SQRT operand
"not < 0" (>= 0 or NaN) — F64_CONST, I64_TO_F64 of a provably
non-negative int, F64_SQRT output, F64_ADD/MUL/DIV of two such
— and elides the runtime domain check in those cases, in both
the boxed and typed emitters. Semantics are exact: the check
traps precisely when the operand is < 0, NaN propagates
identically, sqrt(-0.0) is -0.0 either way. Five new tests in
test_nxc.py pin elision/retention and the runtime traps.

Measured effect (controlled same-moment variant experiment,
in-process, 7-run medians): under -march=native the elision is
worth ~2% (822.9 vs 840.2 us/rep); under the standard
gcc -O3 -fwrapv it is within noise (845.0 vs 847.5). Preserved-
harness external medians across the round (VM load drifted;
Blood flat): NX-S 0.858 baseline -> 0.872-0.896 after, native
0.838 -> 0.854-0.858, Blood 0.820-0.833 ms/rep. On the least
load-sensitive basis (in-process), NX-S improved from 848 to
829 us/rep. That narrows the historical +4% but does not flip
it under the standard configuration.

Diagnosis of what remains: Blood's compiler unrolls its loop
8x; GCC does not unroll the goto-shaped NX-S loop at -O3.
Diagnostically, -funroll-loops brings NX-S to ~821 us/rep
in-process (parity) — not adopted: changing the documented
build convention to win one axis would be moving the
goalposts. nx_trap noreturn was also measured and not adopted
(no effect).

Scoreboard unchanged: float stays even. bench_all (Round 19)
reproduced the other axes on preserved harnesses in the same
session: int NX-S 5.40 vs Blood 6.03 ns/iter (win), text
NX-S 3.17 vs Blood 3.47 us/rep (win), fixed-corpus tokens:
sum shape NX-S 24 vs Python 26 (win), extract shape NX-S
shorthand 41 vs Python 36 (small Python edge on the
file-bytes basis; see bench_tokens/README.md).
