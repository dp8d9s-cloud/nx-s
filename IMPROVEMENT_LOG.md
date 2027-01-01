# NX-S improvement log

## Round 1 — 2026-12-31 (manual kickoff, before the loop starts)
Item: R1 differential fuzzer (tools/nxfuzz.py).
Result: 60 programs (seed 20261231) + 40 (seed 777), zero mismatches
across Python VM / JS / C AOT. The fuzzer immediately earned its keep:
- Generator bugs in the fuzzer itself (missing `+`, psh stack delta)
  — fixed in the generator.
- C AOT bug: main printed fn0's result using a statically inferred
  type; per-slot types vary along paths, so text returns printed as
  int. Fixed with a runtime value tag on NxVal that travels through
  MOV/CALL/RET.
- C AOT bug (heap corruption, SIGABRT): list buffers started in the
  bump arena but grew with realloc. Fixed: list data is malloc'd.
  Regression test added (test_list_growth_beyond_capacity).
Full suite after round: 425 tests PASS.

## 2026-12-31 — schedule loop cancelled by Kenta; back to live rounds
Kenta: no schedule, keep improving in-session. The 4h cron was removed.

## Round 2 — 2026-12-31 (manual) v2.8 gap-fill batch
Gap audit vs mainstream languages, cheapest real gaps first:
comparisons ne/le/not, bitwise band/bor/bxor/shl/shr (count 0..63,
SHL wraps to i64), TEXT find, list pop/rev, map mlen/mdel, negative
literals. Implemented across bytecode/VM/nxstack/nxs.mjs/nxc.
Tests: 432 PASS. Fuzz: 100 programs (incl. new "bits" shape), 0
mismatches. Still missing (audited, not yet built): floats, JSON,
regex, try/catch, first-class functions, imports, switch, text sort.

## Round 3 — 2026-12-31 (manual) v2.9 FLOAT + v2.10 JSON
Kenta picked "both at once" and set the direction: optimize purely
for AI authorship, human readability is not a goal.
- FLOAT (f64): literal syntax, strict typing (no implicit int/float
  mixing), f+/f-/f*/f/ (zero divisor traps), flt/feq, i2f/f2i, fsqrt,
  fstr (canonical 6dp). All runtimes: VM, JS, C AOT (tag 3 in NxVal,
  nx_ftoa). F64_CONST carries the IEEE-754 bit pattern as a u64.
- JSON: jparse/jstr with the CHA-X value model (null->0, bool->1/0),
  node/size/depth limits, invalid input traps. VM + JS (C rejects:
  maps are out of its scope). Literal escapes \" and \\ added to both
  scanners so JSON text can be written inline.
Tests: 443 PASS. Fuzz: 90 programs incl. float/json shapes, 0
mismatches. Site rebuilt and redeployed (deploy6, all routes 200).
Known parity debt: nxfast.mjs now lags v2.8-v2.10 ops (roadmap R2).

## Round 4 — 2026-12-31 (manual) v2.11–v2.14: everything remaining
Kenta: "全部やる" — the whole remaining gap list in one round.
- v2.11 tsort (TEXT list sort) + switch sugar sw{...} (compiler
  dispatch, statically depth-checked, @labels via nxasm).
- v2.12 try/endtry: one-shot trap handlers. Handler blocks are a
  separate static depth domain (entered with trap code 1 on the
  stack); the compiler resets depth simulation at handler targets.
  VM handlers are frame-local with unwinding. NOTE: during this work
  a careless script edit corrupted chax_pl_vm.py (duplicated segment);
  it was recovered by de-duplication and the full suite went green
  again before any new feature landed. A tools/ backup snapshot was
  taken right after recovery.
- v2.13 function values: f<id> + clv<argc> (CALL_IND, validated at
  runtime), and nxasm imports: use:min / cl@min.2 over a stdlib name
  registry.
- v2.14 regex: Thompson NFA engine (nxregex.py + JS port) — linear
  time, no backtracking, ReDoS impossible by construction; subset
  grammar, everything else traps. 20-case cross-runtime battery
  matches exactly, including the classic (a+)+$ bomb.
- nxfast parity: numeric charter completed (comparisons, bitwise,
  floats, switch, try, clv, negative literals) and two latent parity
  bugs fixed (JS int division by zero silently gave Infinity; same
  in nxfast). Cost: ~+6% on the speed bench (314 vs 296 ns/iter)
  from the larger dispatch + handler wrapper; C AOT remains the
  speed champion at ~6.5 ns/iter.
Tests: 455 PASS. Fuzz: 110 programs incl. try/rx shapes, 0
mismatches. Site redeployed on the new JS runtime (deploy7).

## Round 5 — 2026-12-31 (manual) brush-up + comparisons
- R3 constant folding: adjacent literal binops fold at compile time
  (2 3 + 4 * compiles to a single const 20). Trap semantics preserved
  (div/mod by zero and bad shifts never fold); pushes that are jump
  targets are excluded. Fuzzer re-verified 0 mismatches.
- R5 stdlib round 2: abs(14), gcd(15), pow(16) with names for use:/cl@.
- Generation bench round 2 (new-feature tasks, 24/24 verified):
  NX-S 285 vs Python 353 tokens (-19%). Per-task loss on JSON/map
  extraction (+23% Python) — recorded honestly in BENCH_GEN2.
- Found and fixed a C runs-mode measurement bug: main accumulated by
  STATIC inferred type; a float program sharing a stack slot with int
  work was misclassified, and GCC dead-code-eliminated the float
  pipeline (an earlier ~0.13ms float reading was measuring gutted
  code). Runs mode now accumulates by runtime tag; real C float
  number is ~0.89 ms/call for the 200k sqrt-sum.

## Round 6 — 2026-12-31 (manual) Blood rematch + C backend v2.15
- Unboxed int64 codegen in nxc.py: functions proven all-int by the
  (raw, un-defaulted) inference are emitted as raw int64_t code with
  a boxed wrapper; the candidate set is closed under calls.
- Sign analysis (dataflow over the IR): div/mod emit the unsigned
  form when both operands are provably non-negative. This was the
  whole remaining int-speed gap (signed % costs ~20%: hand-written
  C control experiment). Int bench: NX-S 5.44 vs Blood 6.05 ns/iter
  — NX-S takes the speed axis.
- C AOT R4 completed: NxList now stores tagged NxVal elements;
  TEXT_JOIN (single-allocation, code-point-capped) and TEXT_SPLIT
  implemented natively. LIST_GET/LIST_POP no longer overwrite the
  element tag. Fuzzer gained a join shape; 458 tests PASS.
- Full Blood rematch recorded in BENCH_BLOOD2_20261231.md: NX-S
  wins tokens (both benches), int speed, size, build time, regex,
  sandbox; float is a tie; append-heavy text building is Blood's
  one clear win (mutable buffers vs value semantics — accepted as
  a model trade, not chased with hacks).

## Round 7 — 2026-12-31 (manual) builder + elisions, Blood rematch 2
- v2.16 TEXT_BUILDER (bnew/badd/bfin) on all four layers (VM, JS,
  C AOT, spec). C stores a growable byte buffer with a manual copy
  loop (a memcpy PLT call per chunk dominated append loops).
- Compiler store elision: a `>n` store is dropped when the stack top
  is provably the same object already in register n (identity
  tracking across in-place container mutations: psh/badd/set/mdel/
  pop). Jump targets and handler entries reset the tracking.
- C tag elision for pure-numeric functions (tags set once at RET).
  Note: it does NOT engage for the float bench — stack slots mix
  int/float, so their raw type is BAD. Recorded honestly.
- Rematch: text append 155 -> 83 us/rep (Blood 12), float 0.913 vs
  Blood 0.872 ms/rep. Both remaining gaps trace to the boxed NxVal
  register machine; the full fix is typed-register codegen, which
  is a project of its own, not an incremental patch.
- Suite: 465 tests PASS, fuzzer clean.

## Round 8 — 2026-12-31 (manual) typed-register codegen
- nxc.py gained a third codegen tier: per-pc type dataflow (types
  before/after every instruction, list element kinds tracked in
  parallel) splits each stack slot into one C variable per
  (register, type) pair; named registers keep one derived type.
  Functions that qualify are emitted with raw int64_t / double /
  NxStr* / NxList* / NxBuilder* values and a boxed wrapper.
  Fail-closed: BAD merges, fluid named registers, operand-kind
  mismatches and signature mismatches stay on the boxed path.
- The test suite caught a real bug the fuzzer missed: LIST_GET on a
  TEXT_SPLIT result extracted .i instead of .s. Root cause: element
  kinds were not tracked. Fixed by the parallel element-kind
  dataflow; the fuzzer gained a splitget shape.
- nx_cp_len is now SWAR (code points = bytes - continuation bytes):
  the byte-wise scan had silently dominated text measurements
  (two full scans per bench call: builder finish + tlen).
- Final rematch: int 5.39 vs Blood 6.03 ns/iter (NX-S), float
  0.907 vs 0.883 ms/rep (Blood +2.7%, sqrt-throughput bound),
  text 57 vs 12 us/rep (Blood; build+finish alone is ~35 us).
  Text improved 155 -> 57 us across rounds 7-8; the residual gap
  is the stack machine's instruction multiplicity per loop
  iteration (~2x Blood's op count), which needs loop-level IR
  optimization (induction-variable collapse), not C tweaks.
- Suite: 465 tests PASS; fuzzer 330 programs / 3 seeds, 0 mismatch.

## Round 9 — 2026-12-31 (manual) loop optimization project
- Copy forwarding over reaching definitions in the typed emitter
  (MOV chains resolve to the home variable; dead MOVs elided;
  adjacent def+MOV pairs coalesce into the destination variable).
  Correct but speed-neutral: GCC was already removing those copies.
- The real costs were elsewhere, found by decomposition:
  nx_cp_len's popcount chain (13us per 30KB standalone) — first
  SWAR, then a 4-way unrolled popcount.
- NxStr now caches its code-point count (cps field, maintained by
  every constructor; pool constants precompute it in Python;
  builders accumulate it per chunk). tlen is O(1), builder finish
  no longer scans. This is a general runtime win, not a bench trick.
- Text bench: 155 -> 31 us/rep across rounds 7-9 (Blood 12). The
  residual is the append loop's serial len load/store chain vs
  Blood's compile-time-literal push inlining.
- Float: 0.908 vs Blood 0.872 ms/rep (sqrt-throughput bound).
- Suite 465 PASS; fuzzer clean on all seeds run.

## Round 10 — 2026-12-31 (manual) beat-Blood campaign
- const-correctness on all read-only NxStr parameters (principled;
  lets the compiler treat pool strings as immutable).
- nx_builder_add copy reverted to plain memcpy: a hand-written
  floor test showed the manual word loop cost ~6ns/chunk more.
- Rejected by measurement: finish-time code-point scan instead of
  per-add cps maintenance (55.7us vs 30us — in-situ scans over the
  finished buffer are cache-expensive). Per-add cps stays.
- Floor test insight: the builder algorithm itself runs 3.5us/call
  with a literal chunk and 12us with a runtime chunk when the
  header lives in registers; the generated loop pays ~2.5x for
  heap-header field traffic (Blood's bench string is a stack
  local in main, fully register-promoted). Closing that needs
  escape analysis / stack promotion in the C backend.
- Float verdict: with -march=native (Blood also targets the host
  by default) NX-S 0.863 vs Blood 0.871 ms/rep — NX-S edges it;
  under generic -O2 Blood leads by 3%.
- Text stands at Blood 12.0 vs NX-S 32.1 us/rep (was 155+).

## Round 11 — 2026-12-31 (manual) escape analysis + rope builder
- Escape analysis in the typed C emitter (_builder_holds): a
  builder whose value never leaves the function (no call argument,
  list element, or return) and never merges with another builder
  is promoted to scalars (segment-block head/tail, len, cps).
- The builder itself became a rope: chunks are immutable, so add
  records (data, len, rep) segment references in arena blocks of
  512; finish copies each byte once. Segment coalescing merges
  repeated chunks (rep counter, filled by exponential self-copy)
  and contiguous slices. Measured floor work showed the old
  growing-buffer design spent ~10us per call re-copying its
  payload at every doubling, and a per-segment memcpy finish
  cost ~4ns per segment; both are gone.
- Text bench: 155 -> 11.2 us/rep, Blood 12.0. NX-S wins text.
- Correctness: suite 465 PASS, fuzzer clean, and a mixed
  repeat/contiguity builder case matches the VM exactly.
- Final scoreboard vs Blood: 9 wins, 2 even (float, JSON),
  0 losses.

## Round 12 — 2026-12-31 (manual) v2.17 hardening / vulnerability hunt
Adversarial probing found and fixed:
- Call depth: C AOT had NO limit (deep recursion = native stack
  overflow) and JS let RangeError escape runProgram. All backends
  now trap at depth > 64, matching the reference VM (C checks a
  counter at every call site, trap 252; JS counts in callFn and
  converts RangeError to Trap). Boundary parity 62 ok / 63 trap
  verified on VM, C and JS.
- JSON: the VM died with RecursionError at nesting ~3000 (host
  crash, not a trap) and a lone-surrogate string crashed the
  Python host at encode time. JSON_PARSE now rejects depth > 128
  and lone surrogates in strings and keys on VM and JS; nxweb
  encodes bodies with errors='replace' as a safety net. Also
  fixed: JSON integers of exactly -2^63 were wrongly rejected.
- Integer discipline: the base CHA-X VM deliberately keeps exact
  arithmetic (its HIR layer compiles its own u64 range checks;
  wrapping in the VM broke 15 base tests and was reverted). NX-S
  now enforces i64 at its own layer: nxstack rejects literals
  outside [-2^63, 2^63-1] and its constant folder wraps
  ADD/SUB/MUL/DIV results to i64 (folded programs now match the
  C AOT exactly); JS/fast-JS trap on out-of-range literals.
- Fuzzer: new edge (boundary values through registers) and
  edgefold (folded boundary literals, VM vs C) shapes; the JS
  harness now transports big integers losslessly via BigInt
  (V8's shortest-round-trip printing had faked mismatches).
  900 programs x 6 seeds: 0 mismatches.
- Documented residuals: runtime INT64_MIN / -1 and * -1 (VM
  exact 2^63 vs C wrapped INT64_MIN); JS Number precision above
  2^53 (bit ops/shifts stay exact via BigInt); unknown escapes
  drop the backslash on all runtimes.
- Suite: 482 PASS (17 new in test_nxv217). Benches unchanged
  (int 5.41 vs Blood 6.05, text 11.2 vs 12.2). Site redeployed
  with the hardened JS runtime.

## Round 13 — 2026-12-31 (manual) v2.18 LIST_SET + NX Harrier
- v2.18 LIST_SET (0x71, `lset`): indexed in-place list write,
  bounds-trapped, alias-visible like LIST_PUSH. Implemented in
  VM / nxstack / JS / C (boxed + typed), spec + 7 tests. Lists
  could previously only grow and be read; fixed-size mutable
  state arrays need this.
- NX Harrier: a Space Harrier-style pseudo-3D shooter written
  entirely in NX-S (~11.6 KB source, 24 sections incl. stdlib).
  Per frame the browser shim calls runProgram with capability
  (7,20) = [state, inputBits, frame]; the program mutates the
  320-int state list and returns a flat draw-command list
  (rect/circle/line/glyph). Enemies (5 types), bullets, enemy
  fire, collisions, particles, waves, HUD, title/game-over —
  all NX-S. Shim does canvas, keys/touch, WebAudio beeps,
  shake, localStorage best score.
- Verified: full compile (stack discipline), headless playtest
  (all mechanics + 3600-frame soak, 0 traps, ~3.3 ms/frame),
  and a live end-to-end run using the production page bytes and
  the production runtime.
- Deploy note: the execute channel's argv limit (~128 KB) forced
  the runtime into its own Worker (nxs-runtime) with CORS; the
  main bundle is 114 KB (payload 129 KB — close to the limit;
  future growth should split more aggressively).
- Suite: 489 PASS.

## Round 14 — 2026-12-31 (manual) NX Harrier v2 + image draw command
- Stages: 20 stage-kills advance; 4 rotating background themes;
  enemy speed/spawn/fire/HP scale with stage. Boss every 3rd
  stage (approach/strafe/bob, 3-way spread, HUD HP bar, big
  score, guaranteed power-up drop). Power-up item: 12% drop,
  15 s twin shot with HUD countdown. All logic in NX-S
  (fn23 update grew boss/item/stage blocks; HUD shows STAGE,
  TWIN timer, boss bar; stage/WARNING banners in main).
- 60 Hz logic retune (all speeds/timers rescaled from the 30 Hz
  original); the shim steps at 16.7 ms, 30 FPS mode renders
  every other tick. BGM: WebAudio synthwave loop + new SFX
  codes 5/6, mute toggle, fullscreen button, FPS toggle.
- Draw protocol v2: cmd 5 = image(assetId, x, y, w, h),
  emitted by fn29 for the boss body. Shim resolves ids through
  its ASSETS manifest, preloads, drawImage when loaded, and
  falls back to vector circles when not — the game never
  depends on an asset existing. Assets are served by the
  nxs-runtime Worker (/assets/boss.svg, a placeholder) because
  the deploy argument limit (~128 KB) forbids inlining them
  into the nxs-demo bundle.
- The game source also moved out of the page: the shim fetches
  /harrier.nxs from the runtime Worker. With HEAD OG/Twitter
  meta added and FOOT/HEAD trimmed, the site payload is
  127,827 bytes (deploy10 was 129,296). PWA: manifest +
  service worker + icon served by the bundle handler;
  home-screen installable.
- Bugfix found on the way: reset() zeroed BEST and the shim
  then persisted 0 over the saved best score. The program now
  preserves BEST across resets and the shim only persists
  increases.
- Verified: playtest 40 checks PASS (incl. boss/image/soak
  7200 ticks, 0 traps), suite 489 PASS, production E2E with
  live bytes (game source byte-identical, cmd 5 emitted,
  asset 200 image/svg+xml, all routes 200).

## Round 15 — 2027-01-01 (manual) language brush-up batch (v2.19)
- Item 1 (jparse TEXT parity): nxs.mjs's JSON reviver returned bare
  JS strings; the VM (ChaXText) and nxsa.mjs (locally patched)
  return TEXT, so esc/cat/xeq/tlen/split trapped on parsed strings
  in the sync runtime only. The wrap now lives in nxs.mjs itself
  and make_nxsa.py's patch-in replacement was removed. Parity
  cases (jparse -> esc/cat/xeq/tlen/split chains) are in
  tools/test_nxr14.py and pass on VM + JS.
- Item 2 (grammar catch-up): NX_S_GRAMMAR.md gains the missing
  v2.16 TEXT BUILDER and v2.18 LIST_SET sections plus a v2.19
  section covering everything below.
- Item 3 (map shorthand sugar, v2.19): g"k" / s"k" / h"k" / d"k"
  fuse a literal key with mget / set / has / mdel. nxstack resolves
  the key through the literal pool and emits exactly MAP_GET /
  MAP_SET / MAP_HAS / MAP_DEL; nxs.mjs merges the fused forms into
  the long-form branches (same messages, same semantics, including
  the VM's SAFE_TOKEN key rule on MAP_SET). Keys are single
  whitespace-free tokens; spaced keys use the long form. Measured
  on T4-shaped programs (cl100k): extract x3 43 -> 38 tokens,
  build x3 39 -> 34, extract x6 79 -> 69 — a real but modest
  ~12-13% (about 1.7 tokens saved per access). The remaining T4
  gap is Python's .values()-style bulk access, not key spelling.
- Item 4 (trap diagnostics): uncaught VM trap messages gain an
  [op=NAME] suffix (the pc was already there); nxs.mjs messages
  gain [item N: tok]. Only message text changed — try/endtry
  handlers still receive exactly code 1. Compile-time errors were
  already structured (NXE@<index>: stmt/expected/got/fix), so
  nxc/nxstack needed no change.
- Item 5 (nxfast TEXT charter): literals + cat / tlen / tchar /
  tslice / xeq now run on the fast path with nxs.mjs semantics,
  as long as TEXT stays on the stack; TEXT into a named register
  or a call argument traps there (Float64 register file). Parity:
  tools/test_nxfast_text.mjs all PASS. Numeric cost of the wider
  charter, measured A/B on a register-loop kernel (best of 7,
  interleaved): 203 -> 222 ns/iter (~+9%), from the STORE type
  guard and wider dispatch.
- Production: both Workers redeployed (runtime payload 106,420;
  site payload 129,440 — the sugar branches were merged into the
  long forms to stay under the 130,000 deploy guard). E2E on
  production bytes: runtime contains the fix; harrier/buster
  sources byte-identical after strip; BUSTER playtest all
  functional checks PASS (its <8 ms/tick perf check read
  9.47 ms/tick, but the pre-round runtime A/B read 9.49 in the
  same window — VM load, not a regression); Harrier driver on
  production bytes: title -> play, 3600-frame soak, 0 traps.
  All nxs-demo routes 200; SNS re-verified 41/41 on the
  regenerated nxsa. Note: the original Round 13 Harrier playtest
  script was never saved to the workspace; the production driver
  covers phase transitions + soak, not the old 40 checks.
- Suite: 499 PASS (skip 26) = 489 + 10 new (test_nxr14).
  Fuzzer: 750 programs over 5 seeds, 0 mismatches. NX bot 34/34.
