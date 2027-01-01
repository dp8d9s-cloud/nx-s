# Bulk map access (v2.20) — T4-shaped token re-measurement, 2027-01-01

Method: complete, runnable programs; NX-S results verified on the
reference VM (sum = 60), Python by exec; tokens are cl100k over the
full program text (NX-S including the `s1` header and checksum,
Python as written). Task shape is BENCH_GEN2's T4 "JSON extract":
a JSON object text is given and its numeric values are extracted /
aggregated. The original round-2 model samples are not archived, so
these are canonical hand-written equivalents, measured on one
consistent basis (Round 15's fragment basis gave long 43 -> shorthand
38 for extract x3; absolute numbers differ by basis, rankings are
the point).

| program | tokens (cl100k) | result |
|---|---|---|
| Python extract `d["a"]+d["b"]+d["c"]` | 41 | 60 |
| Python `sum(d.values())` | 31 | 60 |
| NX-S long form (`"a" mget` x3) | 44 | 60 |
| NX-S v2.19 shorthand (`g"a"` x3) | 40 | 60 |
| NX-S v2.20 `mvals` + sum loop (any key set) | 64 | 60 |

Honest reading:
- Extract-by-known-key (the literal T4 shape): NX-S shorthand (40)
  now edges out the Python extract (41); the long form (44) still
  loses slightly.
- Sum over ALL values: Python's `sum(d.values())` (31) still beats
  NX-S (64). v2.20's gain here is expressiveness, not brevity:
  before v2.20 there was NO way to enumerate a parsed object's keys
  or values at all (the program above was unwritable); now it is
  one bulk op plus an explicit loop. The remaining gap is the loop
  scaffolding — NX-S has no fold/reduce builtin, and Python's
  `sum()` is one. Closing that would take a dedicated aggregate op,
  which is a separate design decision, not part of v2.20.

## nxfast speed (item B, same session, canonical bench_speed kernel)

Register-loop kernel `acc = (acc + i*3) % 1000000007`, i = 1..2,000,000
(bench_speed/bench_speed.nxs), best-of-7 interleaved, one process:

| nxfast variant | ns/iter |
|---|---|
| pre-Round-14 (numeric-only charter) | 309.0 |
| Round 15 (TEXT charter, single loop) | 326.6 |
| Round 16 (split loop: numeric body for text-free modules) | 294.0 |

Failed attempts in the same session, same harness: flattening the
decoded code into parallel typed arrays made it WORSE (370.3 vs
321.2 in that run), and eliding only the STORE type guard was
neutral (329.6). Both were reverted. The split loop recovered the
Round 15 regression and slightly beat the numeric-only baseline,
because the numeric body is again a small, separately compiled
function. TEXT parity (test_nxfast_text.mjs) 17/17 PASS after the
split. Absolute ns/iter varies by machine load (the same r15 file
read 321-332 across runs); the ranking was stable.

## Addendum (Round 17, 2027-01-01) — v2.21 aggregation closes the sum

v2.21 adds a generic `fold` (FOLD 0x74, over the v2.13 function
values; stdlib fn17 `add` / fn18 `mul`) and a dedicated `sum`
(LIST_SUM 0x75). All programs below were re-measured today on one
consistent basis (complete runnable programs, cl100k over the full
text, NX-S including header + checksum; every result verified = 60
on the reference VM / by exec). The Round 16 Python canonical texts
were not archived, so today's Python reconstructions land 5 tokens
under the Round 16 readings (extract 36 vs 41, sum 26 vs 31) while
the NX-S readings reproduce exactly (long 44, shorthand 40) — the
NX-S numbers are basis-independent, the Python ones shift with the
reconstruction, so both bases are shown.

| program | tokens today | Round 16 basis |
|---|---|---|
| Python extract `d["a"]+d["b"]+d["c"]` | 36 | 41 |
| Python `sum(d.values())` | 26 | 31 |
| NX-S long form (`"a" mget` x3) | 44 | 44 |
| NX-S v2.19 shorthand (`g"a"` x3) | 40 | 40 |
| NX-S `mvals` + hand-written sum loop | 61 | 64 |
| NX-S `mvals 0 f17 fold` (+ fn17 section) | 34 | — |
| NX-S `mvals sum` | 23 | — |

Verdict:
- Extract-by-known-key: unchanged — shorthand 40 still edges out
  Python on the Round 16 basis (41) and loses on today's basis (36);
  call it parity. No regression from v2.21 (the new items are purely
  additive; long/shorthand counts are identical).
- Sum over ALL values: the last losing shape is closed. `fold`
  removes most of the loop scaffolding (64 -> 34) but the fn
  section keeps it just above Python's `sum()` line; the dedicated
  `sum` lands at 23, below Python on either basis (26 / 31).
  Design note: the generic fold is the expressive answer, the
  dedicated op is the token answer — both shipped.
