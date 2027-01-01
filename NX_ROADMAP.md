# NX-S self-improvement roadmap

The autonomous improvement loop (Kenta, 2026-12-31: 「言語自律改善」)
works this list top-down, one item per round. Rules for every round:

1. Back up `tools/` to `backups/round-<date>-<item>/` before editing.
2. Implement the item, add tests for it.
3. The full suite (`python3 -m unittest discover -p "test_*.py"` in
   tools/) must pass, plus a fuzz round (`nxfuzz.py --count 40`) with
   zero mismatches. If anything fails and cannot be fixed within the
   round, restore the backup and record the failure instead.
4. Append the round to IMPROVEMENT_LOG.md (item, result, test counts).
5. If the round changes the website, rebuild and redeploy Worker
   `nxs-demo` with the established bundle procedure and verify the
   affected routes with curl.
6. Never push to the canonical GitHub repo. Never weaken the
   capability boundary, fail-closed traps, or size/step limits.
7. When the list is empty, report that to Kenta and stop the loop.

## Backlog

- [x] R1 Differential fuzzer (nxfuzz.py): random programs checked
      across Python VM / JS / C AOT. (infrastructure for safe autonomy)
- [x] R2 nxfast.mjs parity: numeric charter completed in round 4
      (v2.8–v2.13 numeric ops incl. floats/switch/try/clv).
      Round 15 extended the charter to basic TEXT (literals +
      cat/tlen/tchar/tslice/xeq, register/argument slots stay
      numeric-only); list/map/JSON/regex stay on the interpreter
      by charter and decode rejects them cleanly. Round 16 split
      the loop so text-free modules keep the numeric fast body.
- [x] R3 Compiler constant folding: landed in Round 5 (literal
      arithmetic folded in nxstack; trap semantics preserved —
      literal-zero division and out-of-range shifts are NOT
      folded, they still trap at runtime).
- [x] R4 C AOT: TEXT_JOIN and TEXT_SPLIT native in C: landed in
      Round 6 (NxList elements became tagged NxVal arrays).
- [x] R5 stdlib round 2: landed in Round 5 with a different set
      than originally sketched — fn14 abs, fn15 gcd, fn16 pow.
      The sketched `sum(list)` arrived later and better: as the
      dedicated LIST_SUM opcode plus generic fold in v2.21
      (Round 17), with stdlib fn17 add / fn18 mul for fold.
      The sketched repeat / index_of were never implemented;
      they move to R9 below.
- [x] R6 Site: /sort page — landed in Round 20. The route takes
      the `q` query text, splits it on spaces, strictly parses
      each token with `num`, sorts the int list (LIST_SORT),
      and joins it back — split/num/sort/join end to end,
      entirely in NX-S. (The sketch said "sort the words";
      the shipped page sorts integers, since LIST_SORT is
      int-only and numeric order is the honest demo:
      100 9 10 -> "9 10 100".)
- [x] R7 Bench harness: landed in Round 19 as bench_all/
      (bench_all.py rebuilds and runs the int, float, text and
      fixed-corpus token benches from workspace-preserved
      sources only, and appends one row per run to
      bench_all/BENCH_HISTORY.csv). Broader than the original
      sketch: float included, every harness preserved
      (bench_speed/, bench_float/, bench_text/, bench_tokens/),
      token axis is a fixed corpus count, not live generation.
- [x] R8 Error quality: landed in substance in Round 15 —
      runtime trap messages now name the opcode (VM:
      [op=I64_DIV]) or the source item (JS: [item 2: /]), and
      compile errors already emit the structured
      NXE@<index>: stmt/expected/got/fix form. A formal
      top-10-case audit was not run as a separate exercise.
- [x] R9 stdlib additions from the original R5 sketch:
      landed in Round 20 as plain NX-S stdlib sections (no
      new opcodes) — fn19 repeat(text, n) (a `cat` loop;
      n <= 0 -> "", TEXT cap bounds the result) and fn20
      index_of(list, v) (first index or -1; int elements
      only — the VM traps on TEXT elements at `eq`, nxs.mjs
      never matches there; see NX_S_GRAMMAR.md). Callable
      as cl@repeat.2 / cl@index_of.2. (sum was covered by
      R5/v2.21.)
- [ ] R10 Float speed vs Blood: the residual gap is Blood's
      compiler unrolling its loop 8x (diagnosed Round 19).
      Closing it would take emitter-level loop unrolling in
      nxc or a build-convention change; deliberately not
      claimed. The Round 19 float-sign analysis (sqrt domain
      check elision) narrowed but did not flip it.
- [x] R11 Site copy consistency: fixed in Round 20. The home
      and /bench cards no longer cite the retracted Round 11
      text absolutes (11.2 vs 12.0 us); they cite the
      bench_all preserved-harness row (text 3.17 vs 3.47
      us/rep) and say so. The bench float and int lines were
      aligned to the same basis in the same pass; the
      9-win / 2-tie / 0-loss score copy was verified against
      the confirmed scoreboard. test_nxsite pins the copy.
