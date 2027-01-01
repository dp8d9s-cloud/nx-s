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
- [ ] R6 Site: /sort page — split the `q` query text, sort the words,
      join them back (shows off split/sort/join end to end).
      STILL OPEN (the v2.7 sort/split ops it showcases exist;
      only the page is missing).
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
- [ ] R9 stdlib additions from the original R5 sketch, still
      unimplemented: repeat(text, n) and index_of(list, v).
      (sum was covered by R5/v2.21; these two remain.)
- [ ] R10 Float speed vs Blood: the residual gap is Blood's
      compiler unrolling its loop 8x (diagnosed Round 19).
      Closing it would take emitter-level loop unrolling in
      nxc or a build-convention change; deliberately not
      claimed. The Round 19 float-sign analysis (sqrt domain
      check elision) narrowed but did not flip it.
- [ ] R11 Site copy consistency: the home page's scoreboard
      card still cites the Round 11 text absolutes
      (11.2 vs 12.0 us), which Round 17/18 explicitly
      retracted. Update the card to the preserved-harness
      numbers (3.21 vs 3.46 us/rep, Round 18 basis).
