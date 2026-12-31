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
      (v2.8–v2.13 numeric ops incl. floats/switch/try/clv). Text/list/
      map/JSON/regex stay on the interpreter by charter; decode
      rejects them cleanly.
- [ ] R3 Compiler constant folding: fold literal arithmetic
      (`60 60 *` -> `3600`) in nxstack, keeping trap semantics
      (division by literal zero must still trap at runtime, not fold).
- [ ] R4 C AOT: TEXT_JOIN and TEXT_SPLIT (list-of-text in C).
- [ ] R5 stdlib round 2: fn14 sum(list), fn15 repeat(text, n),
      fn16 index_of(list, v) -> index or -1. With tests.
- [ ] R6 Site: /sort page — split the `q` query text, sort the words,
      join them back (shows off split/sort/join end to end).
- [ ] R7 Bench harness: bench_all.py runs the int bench, text bench
      and token bench, appends one CSV row to BENCH_HISTORY.csv so
      regressions are visible across rounds.
- [ ] R8 Error quality: audit the 10 most common NxError cases and add
      a concrete fix suggestion to each that lacks one.
