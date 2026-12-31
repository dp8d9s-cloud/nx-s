# TEXT bench + C AOT v2 (2026-12-31)

Task: build a 30,000-char string by 3,000 concatenations of a 10-char
chunk in a loop, then take its length. Result 30000 on all runtimes.

| runtime | time |
|---|---|
| NX-S C AOT v2 (gcc -O3) | 2.40 ms/call |
| NX-S JS (nxs.mjs) | 18.0 ms |
| NX-S Python VM | 24.9 ms |

C AOT v2 (tools/nxc.py) now covers TEXT (concat/len/char/slice/escape/
eq/int<->text) and int lists (new/push/get/len/sort) in addition to the
integer subset, via a tagged-union register file (NxVal) — per-slot
types vary along paths in stack code, so one C variable per register
cannot be statically typed; the union carries all three banks and the
op selects its bank. Strings are UTF-8, code-point semantics match the
VM. Allocations come from a 512MB bump arena; the --runs harness resets
the arena between calls (single-shot programs just exit). Maps,
capabilities, TEXT_JOIN and TEXT_SPLIT remain interpreter-only and are
rejected with a clear error.

Integer speed unchanged: 6.5 ns/iter on the Blood-parity bench
(59,160,000 total, matches).
