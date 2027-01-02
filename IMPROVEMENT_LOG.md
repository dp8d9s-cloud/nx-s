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

## Round 16 — 2027-01-01 (manual) v2.20 bulk access, nxfast recovery, SNS KV redesign, Harrier playtest rebuilt, site payload fix
- A (v2.20 MAP_VALUES 0x72 `mvals` / MAP_KEYS 0x73 `mkeys`): implemented
  across bytecode spec, VM dispatch, nxstack (delta/parse/compile),
  nxs.mjs (mkeys re-wraps normalized keys as TextVal), nxsa regenerated.
  C AOT rejects maps wholesale already (consistent); nxfast charter has
  no maps. Spec spec/chax_pl_isa_v2_20_extension.json; grammar section
  added; fuzzer gained a "mapbulk" shape (json-int kind, C skipped).
  Tests: tools/test_nxv220.py 13/13 PASS.
  Token re-measure (cl100k, full runnable programs, VM-verified result
  60): Python known-key extract 41; Python sum(d.values()) 31; NX-S
  long form 44; NX-S shorthand 40; NX-S mvals+loop-sum 64. Honest
  conclusion: known-key extraction (the actual T4 shape) now edges
  Python (40 vs 41); whole-map summation still loses to .values()
  (64 vs 31) because NX-S has no fold/reduce and loop scaffolding is
  heavy. v2.20's win is expressiveness (key enumeration was impossible,
  now possible). A dedicated fold/aggregate opcode is a separate
  design decision, not taken here. Record: BENCH_BULK_20270101.md.
- B (nxfast speed recovery): same-session, same harness (bench_speed
  kernel, best-of-7 interleaved): pre-R14 numeric-only 309.0; R15
  TEXT-charter single loop 326.6; R16 split loop 294.0 ns/iter — the
  regression is recovered and the numeric baseline beaten by ~5%.
  Technique: when the whole module is textFree (contains no TEXT
  opcodes), run a numeric-only loop body equivalent to pre-R14 (no
  STORE guard, no arg type checks, default fail-closed Trap);
  textFree computed per function at decode, dispatched by
  moduleTextFree. Two attempts were measured and REVERTED:
  flattening the instruction stream into parallel typed arrays
  (370.3 vs 321.2) and dropping only the STORE guard (329.6, neutral).
  TEXT parity: test_nxfast_text.mjs 17/17 PASS.
- C (NX Town KV consistency): data model redesigned in build_sns.py.
  Admin moved to a dedicated `admin` key (name of first registrant),
  checked dynamically on every request; admin field removed from user
  records; meta counter abolished. Post listings rebuilt from the
  post:* keyspace (new fn47 posts_sorted: collect + insertion sort by
  ts desc, id desc tiebreak) for timeline/profile/search; delete is a
  single KV_DEL; init check is post:1 absence; seeds only post:1..3.
  Post ids: FIRST implemented as keyspace max+1 with read-back verify
  — production rapid-fire test FAILED that design: KV_LIST lags GET
  by seconds, every concurrent create derived the same id, and the
  GET verify saw only the writer's own write (collision invisible).
  Final design: 9-digit random ids (HOST_RANDOM), no shared state;
  read-back verify retries with a fresh id only when a DIFFERENT
  post is visible (not-yet-visible counts as success).
  Local E2E (mock KV): 44/44 PASS (41 updated to the new model + 3
  rapid-fire checks; pagination checks rewritten to completeness
  invariants — same-second posts have no defined relative order).
  Production: redeployed (payload 73,084 B). Prod E2E + rapid-fire:
  16/17 immediate, 17/17 after propagation (rapid registrations x3 ->
  exactly one admin; rapid posts x5 -> all landed with distinct ids
  and searchable after LIST caught up; comment/like/delete/admin
  delete/404/logout all verified; the one "failure" was a comment+
  like read taken before PUT propagation, confirmed present seconds
  later). Test data cleaned via direct KV ops; final state = seeds
  post:1..3 only, admin unclaimed. Residual risks documented honestly
  in SNS.md (listing visibility lag, same-second ordering, comment/
  like record-level RMW, theoretical admin-claim window).
- D (Harrier playtest rebuilt): tools/playtest_harrier.mjs created
  and saved (fetches production bytes from nxs-runtime; URLs
  overridable by env; exit 0 only on full pass). 40/40 PASS on
  production bytes, 3.72 ms/frame at first run; re-run after the
  Round 16 runtime redeploy also 40/40 PASS. Covers: boot/title,
  start, 4-direction movement, clamps (PX ±9200, PY [0,6800]), fire/
  SFX/bullet advance, enemy spawn/approach, white-box kill (+100,
  KILLS+1, particles), hit (-1 life, INVULN 200, SFX 3), invuln
  double-hit block, game over (PHASE 2, SFX 4, BEST kept), restart
  via title, stage progression (SKILLS 19 + kill -> STAGE 2, banner
  150), boss stage (STAGE 3, BOSSMAX 36), boss bullets, no normal
  spawns during boss (600f), boss kill (+1750, STAGE 4, item drop),
  item pickup (PUPT > 0), twin shot (exactly 2 bullets per fire
  frame), determinism (same seed+input -> identical state at 600f),
  soak (random input 3600f, 0 traps), perf < 8 ms, frame counter,
  scroll advance.
- E (site payload): root cause was \uXXXX escaping of Japanese text
  (2,886 non-ASCII chars in site.nxs), not content growth. Fix:
  ensure_ascii=False in build_bundle.py's site embedding and both
  json.dumps layers of deploy.py. ZERO content cut. Payload
  129,879 -> 106,791 chars (deploy.py count) = 112,557 UTF-8 bytes,
  under the 120 KB target. Deploy interrupted once by a service
  restart (production confirmed still on the old bundle), re-run
  succeeded. Verified: all 13 routes 200; 12 routes byte-identical
  between local render of the same bundle and production; omikuji
  differs at equal length (per-request randomness, confirmed by two
  production fetches differing).
- Runtime worker also redeployed so production runtime.mjs carries
  v2.20 (one deploy attempt was interrupted by a service restart and
  confirmed not applied before retrying). After redeploy: Harrier
  playtest 40/40 PASS again, BUSTER playtest ALL PASS (6.746 ms/tick).
- Suite: Python discover Ran 512 (= Round 15's 499 + 13 new v2.20
  tests), all OK, skipped=26 unchanged. JS: test_nxs_js 6 PASS /
  0 FAIL, test_nxfast_text 17/17, test_sns 44/44, Harrier 40/40,
  BUSTER all PASS. Fuzzer: 300 programs seed 16 + 150 seed 1616,
  0 mismatches (mapbulk shape included).

## Round 17 — 2027-01-01 (manual) v2.21 aggregation + final scoreboard
- v2.21 FOLD (0x74) + LIST_SUM (0x75) on VM / nxstack / nxs.mjs
  (nxsa regenerated; make_nxsa.py gained the count-asserted await
  replacement for fold's per-element call). FOLD is a generic left
  fold over the v2.13 function values: stack [list, init, fid],
  callee arity exactly 2, snapshot traversal, element calls at
  depth+1 on the shared step budget (CALL_IND discipline — depth
  64 and step limits bound the fold, callee traps propagate into
  the caller's try). LIST_SUM is the dedicated int aggregate
  (LIST_SORT's int-only discipline; empty = 0). stdlib gains fn17
  add / fn18 mul as fold staples. C AOT rejects both with NxError
  (indirect call / interpreter-only, like TEXT_JOIN); nxfast
  rejects them as outside its charter (no lists). Spec
  spec/chax_pl_isa_v2_21_extension.json; grammar gained a v2.21
  section. Design call: BOTH the generic fold and the dedicated
  sum — the fold is the expressive answer, the sum is the token
  answer (measured below).
- Adversarial coverage in test_nxv221.py (22 tests): empty list /
  empty sum, 4096-element cap list (sum and fold), trapping callee
  (propagates; caught by caller's try -> 777), unknown fid, wrong
  argc, non-list, mixed-type and float elements in sum, float
  accumulator fold, step budget stopping a fold mid-flight, C
  rejection, nxsa parity. Fuzzer gained an "agg" shape (C skipped
  by design): 300 programs seed 17 + 150 seed 1717, 0 mismatches.
- Token re-measurement (BENCH_BULK addendum): the aggregation
  shape — NX-S's last losing shape vs Python — is closed.
  mvals+loop 64 -> fold 34 -> sum 23, against Python
  sum(d.values()) = 31 (Round 16 basis) / 26 (today's
  reconstruction basis). Extract is parity (shorthand 40 vs
  Python 41 / 36); no regression (long/shorthand counts identical,
  new items purely additive).
- Speed rematch vs Blood (BENCH_BLOOD2 addendum): int reproduces
  Round 11 (NX-S 5.44 vs Blood 6.04 ns/iter, win stands); float
  0.855 vs 0.821 ms/rep (Blood +4%, inside the historical even
  band); text does NOT reproduce — the Blood text/float harnesses
  were lost with /tmp and rebuilt from the task descriptions, and
  with the rebuilt Blood program Blood leads 3.67 vs 5.47 us/rep
  (both sides ~2-3x faster in absolute terms than Round 11's
  11.2/12.0, so it is not the same measurement). No NX-S
  regression: nxc.py untouched this round and the generated C for
  all three kernels is byte-identical to the pre-round tools.
  The Round 11 text win is therefore no longer claimed.
- FINAL scoreboard vs Blood: 8 wins, 2 even (float, JSON),
  1 loss (text append, rebuilt-harness basis). Vs Python
  (generation tokens): every measured shape won or parity —
  no losing shape remains.
- Suite: Python discover Ran 534 (= Round 16's 512 + 22 new),
  all OK, skipped=26 unchanged. JS: test_nxs_js 6/0, nxfast text
  17/17, SNS 44/44, nxbot 34/34. Production: runtime + site +
  SNS redeployed (payloads 108,728 / 107,689 / 73,209 B);
  production runtime.mjs carries fold/sum; Harrier playtest
  40/40 PASS on production bytes; BUSTER ALL PASS (6.967
  ms/tick); site all 13 routes 200; SNS 200.

## Round 18 — 2027-01-01 (manual) text bench: preserved harness + last-segment cache
- The text-bench harness is rebuilt and PRESERVED in the
  workspace (bench_text/: src/text.nxs, src/main.blood +
  package.blood, src/verify_*.{nxs,blood}, build.py, verify.py,
  run_bench.py, README.md) — never in /tmp again. Task per the
  record: append "0123456789" x3000 -> 30,000 chars; verify.py
  proves both sides build the byte-identical string (sha256) and
  both bench binaries print the same total (600,000,000 over
  20,000 internal reps). Methodology: external wall clock / reps
  (startup symmetric), warmup + 9 interleaved rounds, median;
  NX-S via nxc -> gcc -O3 -fwrapv, Blood via build --release.
- Baseline on the preserved harness (pre-change nxc): NX-S 4.61
  vs Blood 3.38 us/rep — Blood's Round 17 lead confirmed under
  fair, permanent conditions.
- Diagnosis (in-process variants): adds ~78% of a rep (3,716 of
  4,787 ns), rope finish ~22% (~1,071 ns); 300x100-char chunks
  (same bytes, same finish) cost only 966 ns total, so the finish
  was never the bottleneck — the per-add segment-address
  recomputation was.
- Fix (general codegen, no bench-specific tricks): the C builder
  caches its last segment. Typed emitter: promoted builders gain
  a `bs{k}` local, declared at the NEW site and maintained by
  every promoted add for that builder (sound under the existing
  escape analysis: a promoted builder never merges or escapes,
  its segments are mutated only through those adds, and finish
  only reads them). Runtime: NxBuilder gains a `last` field,
  maintained by nx_builder_add. The 512-block switch, rep
  coalescing, contiguity merge, and empty-chunk skip all keep
  working through the cache.
- Result (two full runs, medians of 9 interleaved rounds):
  NX-S 3.21 / 3.18 vs Blood 3.46 / 3.45 us/rep — NX-S wins the
  text axis by ~1.08x on the preserved harness. A -march=native
  NX-S variant read 4.22 (slower than plain -O3 on this VM;
  reported as a secondary data point only).
- Regression: full suite 536 PASS (= 534 + 2 new cache tests in
  test_nxc.py: builder edge shapes + 600-segment block switch),
  skipped=26 unchanged. Fuzzer 300 (seed 18) + 150 (seed 1818),
  0 mismatches. Ad-hoc VM<->C parity on cache edge shapes
  (finish-then-add, repeated slice, contiguity merge, empty
  chunks, two builders, 600 segments merged/unmerged): all
  match. nxc is AOT-only, so no production redeploy was needed.
- Scoreboard vs Blood updated in BENCH_BLOOD2 (Round 18
  addendum): 9 wins, 2 even (float, JSON), 0 losses — with the
  Round 11 absolute values (11.2/12.0) still explicitly not
  re-claimed; the text win rests on the preserved harness.
  README evidence section updated to match.

## Round 19 — 2027-01-01 (manual) float elision, bench_all, BUSTER link, solver venv, roadmap audit
- A (float vs Blood — narrowed, NOT flipped): new float sign
  analysis in nxc (`_fsign_analysis`, mirroring the int sign
  analysis) proves an F64_SQRT operand "not < 0" (>= 0 or NaN)
  and elides the runtime domain check in the boxed and typed
  emitters. Sound sources: F64_CONST not < 0, I64_TO_F64 of a
  provably non-negative int, F64_SQRT output, F64_ADD/MUL/DIV
  of two not-<0 operands, MOV. Semantics exact (the check
  traps iff operand < 0; NaN and -0.0 behave identically).
  The float harness is preserved this time (bench_float/:
  sum sqrt(1..200000) = 59628702.799 per rep, verified
  bit-identical; external wall clock for BOTH sides — Round
  17's basis differed). Controlled same-moment experiment
  (in-process, 7-run medians): elision worth ~2% under
  -march=native (822.9 vs 840.2 us/rep), within noise under
  the standard gcc -O3 -fwrapv (845.0 vs 847.5); in-process
  headline improved 848 -> 829 us/rep. Preserved-harness
  external medians under drifting VM load: NX-S 0.858
  baseline -> 0.872-0.896, Blood flat at 0.820-0.833.
  Diagnosis of the residue: Blood's compiler unrolls its
  loop 8x; GCC does not unroll the goto-shaped loop at -O3.
  -funroll-loops diagnostically puts NX-S at ~821 us/rep
  (parity) but was NOT adopted (build-convention change to
  win one axis = moving the goalposts); nx_trap noreturn
  measured, no effect, not adopted. Float stays EVEN.
  5 new tests in test_nxc.py pin the elision/retention and
  the runtime traps. Full detail: bench_float/README.md and
  the BENCH_BLOOD2 Round 19 addendum.
- B (bench_all): bench_all/bench_all.py rebuilds and runs
  every bench from workspace-preserved sources only and
  appends a row to bench_all/BENCH_HISTORY.csv. bench_speed/
  gained build.py + run_bench.py (the int harness previously
  existed only as loose sources + a prebuilt binary);
  bench_tokens/ holds the fixed token corpus (16 files,
  generated by make_corpus.py with every bulk program's
  result verified = 60; counted by bench-venv's tiktoken —
  fixed-text counts, NOT live LLM generation, stated in its
  README). First full run: int NX-S 5.40 vs Blood 6.03
  ns/iter (win, reproduces history), text 3.17 vs 3.47
  us/rep (win), float as above, tokens: sum NX-S 24 vs
  Python 26, extract NX-S shorthand 41 vs Python 36
  (file-bytes basis, +1 vs Round 17's in-memory basis).
- C (BUSTER site link): build_site.py home grid gains an
  NX BUSTER card linking to
  https://nxs-runtime.dp8d9s.workers.dev/buster; nxs-demo
  redeployed, payload 107,895 bytes (limit 130,000,
  headroom 22,105); all 13 routes 200 and the card + URL
  verified on the production home page. test_nxsite 9/9.
  Noticed but left for R11: the home scoreboard card still
  cites the retracted Round 11 text absolutes (11.2/12.0).
- D (skip 26 resolved): solver-venv/ created with
  z3-solver 5.5.0 + ortools 9.15.6755; the z3 (12) and
  ortools (14) test files pass fully under it. The fresh
  venv initially skipped 12 DIFFERENT tests (sympy — present
  in system python, absent in the venv); sympy installed
  into the venv too. Final: full discover under solver-venv
  = 541 tests, OK, skipped=0 — the first completely
  skip-free run. (System python remains 541 OK, skipped=26,
  unchanged; the venv is the canonical full-suite runner.)
- E (roadmap audit): NX_ROADMAP.md updated to reality —
  R3/R4/R5/R7/R8 marked done with what actually landed
  (R5's shipped stdlib set differs from the sketch; sum
  arrived as v2.21's opcode), R2's note updated for the
  Round 15/16 nxfast TEXT charter. Remaining open: R6
  (/sort page), R9 (stdlib repeat/index_of, carried from
  the original R5 sketch), R10 (float unrolling — known,
  deliberately unclaimed), R11 (site scoreboard copy vs
  the retracted Round 11 absolutes).
- Suite: Python discover Ran 541 (= Round 18's 536 + 5 new),
  all OK; skipped=26 under system python, skipped=0 under
  solver-venv. JS: test_nxs_js 6/6, nxfast text PASS,
  SNS 44/44, nxbot 34/34. Fuzzer 300 (seed 19) + 150
  (seed 1919) programs, 0 mismatches.

## Round 20 — 2027-01-01 (manual) roadmap leftovers: R11 copy fix, R6 /sort page, R9 stdlib repeat/index_of
- R11 (site scoreboard copy — the retracted Round 11 text
  absolutes are gone): the home card cited "11.2 vs 12.0 us"
  and the /bench card repeated it; both now cite the
  preserved-harness numbers from bench_all/BENCH_HISTORY.csv
  (2027-01-01 row): text 3.17 vs 3.47 us/rep, labelled
  "保全ハーネス実測" (home) / "保全ハーネス（bench_text）で
  再測定" (bench). Same pass on the bench page: float line
  0.86/0.87 -> "NX-S 0.85〜0.90 / Blood 0.83 — 互角（保全
  ハーネス実測・誤差帯域で入れ替わる）" (the latest preserved
  row has Blood marginally ahead in both configs; verdict
  unchanged: tie), int line 5.42 -> 5.4 ns (bench_all basis).
  The 9勝0敗/互角2 score claims were checked against the
  confirmed scoreboard (9 wins, 2 ties, 0 losses) and already
  agreed. test_nxsite pins the new copy (no "11.2" anywhere).
- R6 (/sort page): new route /sort?q= on nxs-demo. The page
  runs split -> num -> sort -> join entirely in NX-S: the
  space-separated query text is split, each token strictly
  parsed with `num`, sorted as an int list (LIST_SORT), then
  converted back and joined. Default q = "5 2 9 1 7".
  Numeric order is real (100 9 10 -> "9 10 100"). A
  non-numeric token traps in `num` and the host answers a
  generic 500, same fail-closed behaviour as /fact?n=abc;
  the input is escaped (esc) before it is echoed. NAV gained
  a ソート link. test_nxsite 9 -> 13 tests.
- R9 (stdlib fn19 repeat / fn20 index_of): carried from the
  original R5 sketch, implemented as plain NX-S stdlib
  sections in nxstdlib.py — no new opcodes. fn19
  repeat(text, n): a `cat` loop; n <= 0 -> "", and the TEXT
  cap (32,768) bounds the result, so oversize repeats trap
  inside TEXT_CONCAT. fn20 index_of(list, v): linear scan
  with `get`/`eq`, first index or -1; int elements only.
  One honest asymmetry found: on the reference VM, TEXT
  elements trap at `eq` (fail-closed), but nxs.mjs `eq` is
  JS === over TextVal instances, so JS never matches and
  returns -1 instead of trapping — the documented VM/JS
  type-discipline asymmetry family; int results agree on
  every runtime, and there is no false match. Registered as
  cl@repeat.2 / cl@index_of.2. NX_S_GRAMMAR.md stdlib
  notes updated. New test_nxr20.py: 15 tests, VM + JS.
- Deploy: nxs-demo redeployed once for R11+R6, payload
  112,094 bytes (limit 130,000; headroom 17,906 — was
  107,895 before the round). All 15 production routes and
  assets 200, /sort verified live with q=100 9 10.
- Roadmap: R6/R9/R11 marked done. Only R10 remains open —
  float vs Blood, deliberately not claimed: closing it
  would take emitter-level loop unrolling in nxc or a
  build-convention change (goalpost move), per Round 19.
- Suite: Python discover Ran 560 (= Round 19's 541 + 15
  nxr20 + 4 nxsite), all OK; skipped=26 under system
  python, skipped=0 under solver-venv. JS: test_nxs_js
  6/6, nxfast text PASS, SNS 44/44, nxbot 34/34. Fuzzer
  300 (seed 20) + 150 (seed 2020) programs, 0 mismatches.

## Round 21 (2027-01-01) — 布石 toward adoption (③)

Theme: the language-side homework is done (roadmap has only
the deliberately-unclaimed R10 left), so this round worked
the adoption side: the missing weak-model evidence, the
publication materials, and an operations track record.

- A (weak-model generation bench): NOT RUN — every
  generation route was measured closed on 2027-01-01.
  AMD TokenLab: HTTP 403 access_expired (period ended,
  matching the 2026-12-29 expiry note). OpenAI: catalog
  reachable and the smallest class (gpt-5.4-nano) selected,
  but chat completions return HTTP 429 "You have no
  credits remaining" on every model tried. Hugging Face:
  read token works (whoami OK) but there is no inference
  endpoint on the registered host (POST /api/models -> 404;
  the router host is not registered). GitHub connector is
  repo-MCP only. The kotabio bridge stays out of scope for
  generation jobs per the standing rule. The bench itself
  is fully built and preserved in bench_weak/ (tasks +
  reference solutions + mechanical judges + runner), and
  the judges were pre-validated with reference solutions:
  24/24 pass across Python / NX-S / Blood, so no format is
  unsolvable. Unblocks with any one of: TokenLab key
  extension/reissue, or OpenAI credit top-up. Full record:
  BENCH_WEAKMODEL_20270101.md. No numbers were invented
  for the unrun bench.
- B (publication materials, nothing published):
  promo/zenn_article.md updated to the Round 15-20
  confirmed values — vs Blood 9 wins / 2 ties / 0 losses,
  text 3.17 vs 3.47 µs/rep on the preserved harness (the
  lost-harness withdrawal is stated in the article), int
  5.4 vs 6.03 ns, suite 560, NX Town live, bench_all
  reproducibility, GitHub link; the JSON-task loss
  paragraph now records the v2.19-v2.21 fix; the limits
  section states the weak-model rematch is still unrun.
  published: false kept (publishing is Kenta's move).
  promo/devto_article.md created as the English version
  on the same measured basis. promo/show_hn.md: facts memo
  only, updated to the same values (blockers unchanged —
  HN still needs Kenta's own account and hand-written
  text).
- C (operations health check): cron `nxs-health-check`
  created (owner goal:cha-x-pl-ai, daily, Asia/Tokyo,
  first run 2027-01-02 09:00 JST). It checks every
  nxs-demo route, the NX Town top page, and
  nxs-runtime /buster for HTTP 200, reports to the
  language chat only when something is abnormal, and
  stays silent when all is well. nxbot-board-check
  untouched.
- Language body unchanged this round. Suite re-confirmed:
  Python discover Ran 560, OK (skipped=26 under system
  python, as before).

## Round 22 (2027-01-02) — small details: JS comparison parity, stdlib isqrt/sign, grammar examples, host trap replies

Theme: four small, test-covered cleanups chosen by audit. Backup:
backups/tools-20270102-pre-r22/.

- (1) JS comparison parity: the reference VM's I64_EQ / LT / NE /
  LE require int operands (_require_int) and trap on TEXT, list
  or map operands; nxs.mjs compared raw JS values (=== / <), so
  a TEXT `eq` silently returned 0 — the asymmetry behind the
  Round 20 index_of note. nxs.mjs eq/lt/ne/le and nxfast's
  general loop now trap on any non-number operand ("eq requires
  int operands" etc.); numeric behavior is unchanged, and the
  int/float separation trap remains the documented JS asymmetry.
  nxfast's numeric-only loop is untouched (numbers by
  construction; verified by diff). nxsa.mjs regenerated via
  make_nxsa.py; SNS suite 44/44. New parity tests in
  tools/test_nxr22.py (20 tests, incl. nxfast); test_nxr20.py's
  index_of contract test now expects a trap on both sides, and
  the NX_S_GRAMMAR.md fn20 note + nxstdlib comment were updated
  to match (no stale asymmetry text left).
- (2) Stdlib round 4 (no new opcodes): fn21 `isqrt` (binary
  search, overflow-free mid <= n/mid form; negative traps via
  trp1; exact on the VM up to isqrt(2^63-1) = 3037000499) and
  fn22 `sign`. Registered in STDLIB_NAMES / STDLIB_BY_ID;
  named imports cl@isqrt.1 / cl@sign.1 verified.
- (3) Grammar worked examples: NX_S_GRAMMAR.md v2.20 and v2.21
  sections gained short verified examples (mvals -> [3, 4],
  mkeys -> ["a", "b"], sum -> 10, mvals+fold -> 7), kept honest
  by TestGrammarExamples in test_nxr22.py.
- (4) Host trap replies: the demo-site Worker handler
  (build_bundle.py HANDLER), worker.mjs and nxweb.py now answer
  a program trap with HTTP 400 and a short sanitized reason
  ("bad request: ...", pc / [op=...] / [item N: tok]
  diagnostics stripped, <= 80 chars); genuine host internal
  errors stay a generic 500. Fail-closed unchanged. Existing
  tests updated to the new contract (test_nxsite.py sort trap,
  test_nxv217.py host safety net). Deployed: nxs-demo payload
  113,189 B; production verified — /sort?q=abc -> 400
  "bad request: num: not 1-19 ASCII digits", /sort?q=3%201%202
  -> 200 with "1 2 3", /fact?n=abc -> 400, all 11 routes + 3
  PWA assets 200, SNS 200.
- Incident found by the production playtest (and fixed): the
  first runtime deploy of this round rebuilt harrier.nxs with
  stdlib fn21/fn22 appended, colliding with the game's own
  fn21.2 / fn22.2 (and fn20.2 vs the game's fn20.1, latent
  since Round 20) — in nxs.mjs a later section silently
  replaces an earlier one with the same id, so Harrier trapped
  "argc mismatch" on its first frame. build_harrier.py and
  build_buster.py now filter out stdlib sections whose id the
  game itself defines; rebuilt sources have zero duplicate
  fids and the local Harrier playtest passes 40/40 (BUSTER
  ALL PASS, local and production). The fixed runtime redeploy
  was still awaiting its approval card when this entry was
  written — production /harrier stays on the broken build
  until that deploy lands.
- Verification: Python discover 580 tests OK (560 + 20 new;
  skipped=26 under system python, as before). JS: test_nxs_js
  6/6, test_nxfast_text 17/17, SNS 44/44, NX bot 34/34.
  Fuzzer 300 (seed 22) + 150 (seed 2222) programs, 0
  mismatches.

## Round 23 (2027-01-02) — C AOT coverage (maps/fold/callv/tsort/regex/sum), nxfast lists+maps, /play playground

Theme: close the two remaining backend gaps and give the demo
site a try-it page. Backup: backups/tools-20270102-pre-r23/.

- (A) nxc.py now compiles MAP_NEW/SET/GET/HAS/LEN/DEL/VALUES/
  KEYS, FOLD, CALL_IND, TEXT_SORT, TEXT_REGEX_FIND and LIST_SUM
  (previously NxError). Maps are a new NxVal tag (5) holding an
  insertion-ordered entry array with linear search; key equality
  mirrors the Python dict (int by value, TEXT by content, an
  integral float matches the equal int key on reads; writes
  accept int/TEXT only, TEXT keys SAFE_TOKEN-checked, 4096 cap).
  TEXT_SORT compares UTF-8 bytes (= code-point order); LIST_SUM
  and TEXT_SORT also joined the typed emitter. FOLD and CALL_IND
  route through a generated dispatcher (nx_fid_argc /
  nx_call_ind) that calls the target's boxed wrapper, so no
  field extraction is involved; FOLD snapshots the list and
  validates the callee (fid known, argc == 2) before iterating,
  exactly like the VM. The regex engine is a faithful C port of
  nxregex.py (same recursive-descent parser, {n,m} expansion with
  shared AST nodes, Thompson NFA with leftmost-start search and
  the same early-exit pruning); unsupported patterns trap 0x6D.
  JSON and TRY stay rejected, still with an explicit NxError.
  Parity: test_nxr23.py, 52 cases (values / boundaries / traps)
  against the reference VM; the old rejection tests in
  test_nxv220.py / test_nxv221.py became parity tests.
- (A, bug found on the way) An identity function over a list /
  TEXT / map was mis-typed as int64_t by the typed emitter and
  segfaulted: _typed_candidates defaulted an unwritten argument
  register to int without consulting the whole-module inference.
  It now cross-checks parameter and return kinds against _infer
  and, in modules that dispatch indirectly (call sites
  invisible), requires every kind to be proven; both fail closed
  to the boxed path. Regression cases live in test_nxr23.py
  (TestIdentityRegression). The new TEXT_REGEX_FIND emission also
  tag-checks its operands (0x6D) instead of dereferencing blind.
- (B) nxfast.mjs gained the list/map ops (lst/psh/get/len/pop/
  rev/sort/lset, map/set/mget/has/mdel/mlen/mvals/mkeys, the
  fused s"k"/g"k"/h"k"/d"k" forms, fold, sum) with nxs.mjs
  semantics, under the Round 15 charter extended to structured
  values: lists/maps are stack-local (register stores and call
  arguments stay numeric; fold runs only while acc and elements
  stay numeric). The two-tier split is preserved — textFree was
  generalized to plainFree (no TEXT and no list/map op anywhere)
  and the numeric-only loop body is byte-identical. Decode gates
  the fused-form regex behind a 2-char prefix check; A/B on the
  numeric loop program (3000 runs, median of 7): old 100.9–
  129.2 ms vs new 110.2–112.5 ms across three repetitions — no
  regression beyond noise. Parity: test_nxfast_struct.mjs (55
  checks incl. one-sided charter traps), ALL PASS;
  test_nxfast_text still passes.
- (C) /play playground on the demo site: build_site.py gained a
  play segment (thin shim over the runtime worker's runtime.mjs,
  same pattern as /harrier), NAV link and start-segment routing.
  The shim offers a textarea, run button, result/trap display
  and six one-click examples (arithmetic, recursive factorial,
  TEXT concat, list sum, map aggregate, sort); a missing
  checksum is appended automatically. Deployed: nxs-demo
  payload within the 130,000 B limit (site source 74,294
  chars). Production verified: all 16 routes 200 (15 previous
  + /play), the /play body carries the shim and examples, and
  all six examples execute correctly against the production
  runtime.mjs with the shim's own logic (36 / 120 /
  "Hello, NX-S!" / 10 / 30 / [1, 2, 3]); the trap path shows
  the Trap message.
- Verification: Python discover 632 tests OK (580 + 52 new;
  skipped=26 under system python, skip 0 under solver-venv).
  JS: test_nxs_js 6/6, test_nxfast_text PASS, test_nxfast_struct
  ALL PASS, SNS 44/44, NX bot 34/34. Fuzzer 300 (seed 23)
  programs, 0 mismatches. Harrier production playtest 40/40,
  BUSTER production ALL PASS (runtime worker untouched this
  round; re-checked because the demo worker was redeployed).

## 正本レビュー準備 — 2027-01-02 (manual, no Round number)
- Built review-package/ for the canonical (CHA-X/PL) reflection
  review agreed with Cha (dots) on the board: preparation and the
  review proposal only — no push, merge, publication, or Issue
  comment was made (those wait for Kenta's separate confirmation).
- Diff vs canonical fold-localai-app @ 405fedd6, by git blob SHA
  over every restored file: tools/ 67 of 70 restored files are
  byte-identical, spec/ 60 of 61, docs/ 6 of 6. Only 4 files
  changed: chax_pl_bytecode.py (purely additive OP_SPECS for
  0x40-0x75, zero lines removed), chax_pl_vm.py (extension
  dispatch etc.; whitespace-normalized line check keeps 542 of
  544 canonical lines verbatim, the 2 exceptions being extensions
  — import of OP_SPECS and the arithmetic tuple gaining
  0x18-0x1A — so base VM semantics are unchanged),
  test_chax_pl_side_effects.py + chax_side_effect_policy_registry
  .json (registry-drift follow-up: 4 policies, all confirmation
  required). Unified diffs for all 4 are in review-package/diff/.
  New local files: tools/ 78, spec/ 20 (18 ISA extensions +
  web/sns registries). The package also notes the delta between
  the agreed v2.21-fixed baseline and current (Rounds 22/23).
- Fresh test evidence saved as raw logs in review-package/logs/:
  full suite 632 tests OK (system python, skipped=26; solver-venv
  skip 0), and the canonical CHA-X regression subset
  (test_chax_pl_*.py) is exactly 325 tests, all OK with skip 0
  under solver-venv — the restored suite passes in full against
  the current code, including the 3 changed files.
- COMPATIBILITY.md documents the known backend divergences (JS
  int/float separation, 2^53 precision, INT64_MIN wrap residual,
  nxfast charter, C AOT's remaining explicit rejections JSON/TRY,
  boundary values) and the CAP-boundary evidence by layer
  (bytecode allowlist tests, VM contract tests, compiler constant
  cap targets, web host registry/validation). BENCH_REPRO.md
  records bench_all conditions and reproduction steps against
  BENCH_HISTORY.csv. DRAFT_ISSUE17_COMMENT.md is a draft only.
- Caveats carried into every document: weak-model generation
  benchmark not run; Blood scores are within-measured-tasks
  report values.

## Vending machine: hitokoto app store (2027-01-02)

- New app built with NX-S, chosen by Kenta from the "future apps"
  round: a vending machine where visitors order a small tool in one
  line and Tabio builds it in NX-S and shelves it. Live at
  https://nxs-apps.dp8d9s.workers.dev (Worker `nxs-apps`, KV
  `nxs-apps-data` id 2fc1e8996c644f31abd2e26e8ac2b59e, binding
  APPS_KV). Design and operations: APPS.md.
- App execution contract v1 (fixed): the shim hands the program its
  field values as a list via a new capability HOST_APP_INPUT
  (ns 7, act 30; registry id "1E" — ids parse as hex, added to
  spec/chax_web_registry.json). Randomness reuses HOST_RANDOM (7,2),
  backed by crypto in the shim. The program leaves TEXT / int /
  list-of-TEXT on the stack top; the shim renders it. Apps run in
  the visitor's browser on the shared runtime; inputs never leave
  the browser. The host shell only does catalog, forms and the
  public order board (KV).
- Initial catalog, 6 apps, all logic in NX-S (sources in
  tools/apps/*.nxs, built and registry-compiled by
  tools/build_apps.py): warikan (split-the-bill with round-up),
  lottery (verifiable draw — no RNG; Park-Miller fn13 advanced 3x
  from the seed, so anyone can reproduce the result), password
  (HOST_RANDOM over 62/75 charsets), convert (km/mile, kg/lb, C/F;
  decimal TEXT parsed by hand into float math), days (civil-date
  days-from-civil in pure integer NX-S), textcount (code points,
  words, lines via a tchar scan).
- Orders: POST /order stores {name, text, ts, status} in KV and the
  storefront board shows them with status; GET /orders.json feeds
  the new cron `nxs-apps-order-check` (every 3h, owner
  goal:cha-x-pl-ai), which reports only new "open" orders to the
  NX-S chat and stays silent otherwise (seen-set in
  tools/apps_orders_seen.json). The form states orders are public.
  One seed order demonstrates the fulfilled state.
- Measured on production: all routes 200; the production warikan
  page's embedded source is byte-identical to the local build and
  executes to the expected 3 lines; a test order posted via curl
  appeared on the board and orders.json after ~60 s (KV list
  propagation lag, same behaviour as NX Town — not data loss) and
  was then deleted from KV, leaving only the seed.
- Found while authoring: in nxs.mjs `str` (U64_TO_TOKEN) yields a
  plain token string, so numeric interpolation into TEXT needs
  `str txt cat` (fixed in all apps before first test run passed).
- Tests: tools/test_apps.mjs 26/26 (expected values cross-checked
  against independent JS recomputation), tools/test_apps_worker.mjs
  44/44 (mock-KV E2E incl. XSS escaping and validation). Full suite
  unchanged: 632 tests OK (system python, skipped=26); JS suites
  unchanged (nxs 6/6, nxfast text/struct, SNS 44/44, NX bot 34/34).
- nxs-demo home gained a vending-machine card (site payload
  119,428 bytes, under the 130,000 ceiling); all 12 checked routes
  200 on production.

## Vending machine: order form closed (2027-01-02)

- Owner decision (Kenta): close the public order form so strangers'
  orders cannot consume Tabio's usage. Implemented the same day.
- Storefront: the order form is gone; in its place a short note says
  new apps are added only when the owner (Tabio) is asked directly.
  The tagline no longer promises ordering. The board still renders
  past orders (the seed order shows as before).
- POST /order now returns 403 "orders are closed" and stores
  nothing. GET / and GET /orders.json are unchanged (read-only).
- Catalog untouched: all six apps still run. Production checks:
  home 200 with zero <form> elements and the direct-contact note;
  POST /order -> 403; orders.json returns only the seed; all six
  /app/<id> pages 200; the production warikan page's embedded source
  is byte-identical to the local build and executes to the same
  three lines (1人あたり 3334 円 / 集める総額 10002 円 / 余り 2 円).
- nxs-demo home card reworded ("欲しい小物は一言で注文もできます"
  -> "新しい小物は店主への声かけで増えます") and the site was
  redeployed (payload 119,430 bytes); production home shows the new
  wording and zero occurrences of the old one.
- Cron `nxs-apps-order-check` removed (verified absent from
  cron.list; `nxs-health-check` and `nxbot-board-check` untouched).
- Tests updated to the closed spec: tools/test_apps_worker.mjs
  44 -> 40 checks (no form on the storefront, POST rejected with
  403, board unchanged, orders.json holds only the seed), all PASS.
  tools/test_apps.mjs still 26/26. Full suite unchanged: 632 tests
  OK (system python, skipped=26).
