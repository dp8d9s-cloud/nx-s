# CHA-X/PL Benchmarks

Updated: 2026-09-18 JST
Status: REFERENCE BASELINE

## Environment

- Windows project clone: `C:\actions-runner\cha-x-pc`
- Python: 3.12
- Branch: `fold-localai-app`
- Harness: `fold-localai/tools/benchmark_chax_pl.py`
- Warmup: 1,000 iterations per case
- Measured: 20,000 iterations per case
- These numbers measure the Python reference implementation, not a future native/AOT runtime.

## 2026-09-18 baseline

| Case | Median | P95 | Mean |
|---|---:|---:|---:|
| Program IR -> CXB compile | 13.4 µs | 15.5 µs | 13.803 µs |
| Decode + verify pure CXB | 12.8 µs | 15.8 µs | 13.173 µs |
| Execute predecoded pure program | 8.4 µs | 8.9 µs | 8.545 µs |
| Execute pure CXB bytes incl. decode/verify | 21.3 µs | 23.3 µs | 21.809 µs |
| Decode + verify CXM1 | 23.7 µs | 25.6 µs | 24.202 µs |
| Execute predecoded CXM1 with one CALL | 11.3 µs | 13.2 µs | 11.611 µs |
| Execute CXM1 bytes with one CALL incl. decode/verify | 38.6 µs | 44.0 µs | 39.659 µs |

Correctness checks:

- pure result = `36`
- module/CALL result = `42`
- pure CXB size = `32 B`
- module CXM1 size = `52 B`

## Interpretation

The first measured bottleneck is not arithmetic/CALL dispatch. Repeated decode + verifier work is larger than the predecoded execution cost. Therefore the next optimization should be a bounded cache of already verified immutable CXB/CXM1 modules before considering AOT/native compilation.

Any cache must preserve:

- capability allowlist identity
- exact byte identity
- bounded memory
- fail-closed behavior on first decode/verify
- no authority widening when registry/capabilities change

## Promotion rule

Do not claim CHA-X/PL is faster than another language/runtime from this microbenchmark. These measurements are only the internal reference baseline used to compare later CHA-X/PL runtime revisions under the same workload.

## 2026-09-18 verified-cache revision

After adding a bounded immutable-byte LRU cache inside each VM instance, the benchmark was split into verified execution, re-verification, and cache-hit paths.

| Case | Median | P95 | Mean |
|---|---:|---:|---:|
| Compile Program IR -> CXB | 13.5 µs | 16.8 µs | 13.928 µs |
| Decode + verify pure CXB | 12.8 µs | 15.9 µs | 13.194 µs |
| Execute already-verified pure program | 4.1 µs | 4.2 µs | 4.121 µs |
| Execute predecoded but re-verified pure program | 8.4 µs | 8.8 µs | 8.571 µs |
| Execute cached pure CXB bytes | 4.5 µs | 4.6 µs | 4.530 µs |
| Decode + verify CXM1 | 23.8 µs | 26.1 µs | 24.394 µs |
| Execute already-verified CXM1 with one CALL | 5.4 µs | 5.6 µs | 5.501 µs |
| Execute predecoded but re-verified CXM1 | 11.3 µs | 13.9 µs | 11.592 µs |
| Execute cached CXM1 bytes with one CALL | 5.7 µs | 7.1 µs | 5.965 µs |

Relative to the original uncached byte-entry baseline, median pure execution fell from 21.3 µs to 4.5 µs (about 4.7x lower latency), and median CXM1 one-CALL execution fell from 38.6 µs to 5.7 µs (about 6.8x lower latency).

Cache constraints:

- exact immutable byte key, per VM instance;
- VM capability allowlist is fixed for the cache lifetime;
- default `max_cache_entries=128`;
- blobs above 64 KiB are not cached by default;
- blobs above 1 MiB are rejected by the reference VM by default;
- first use still performs full decode/verification and fails closed.

This means AOT is not required merely to remove repeated parser/verifier overhead. Future AOT work should target sustained compute or platform integration where native compilation can show a separate measurable win.


## 2026-09-18 Higher IR v0.1 lowering baseline

`VERIFIED_READ` Higher IR was benchmarked against an equivalent hand-authored PackageIR lowering for Action16 battery `< 101`.

Correctness:

- Higher IR CXP1 size: `88 B`
- manual PackageIR CXP1 size: `88 B`
- encoded bytes: **byte-identical**
- canonical HIR CXP1 hex: `43585031014543584d3101000100003b4358423101080c3005000116000031010034020100010202001403030102210203073301a9463603040001170205040102066515030705062301070c435844310101010403626174`

Reference compile microbenchmark on the Windows project machine, 20,000 measured iterations after 1,000 warmups:

| Case | Median | P95 | Mean |
|---|---:|---:|---:|
| Higher IR `VERIFIED_READ` -> CXP1 | 0.837 ms | 1.001 ms | 0.820 ms |
| equivalent manual PackageIR -> CXP1 | 0.324 ms | 0.526 ms | 0.377 ms |

Interpretation: Higher IR currently adds roughly half a millisecond of compile-time validation/lowering work, while runtime bytes are identical. Therefore v0.1 treats this as a frontend ergonomics/safety cost, not a runtime-performance regression. Do not add caching solely from this microbenchmark; optimize only if end-to-end model/compiler profiling shows material benefit.

## 2026-09-18 Higher IR v0.6 optimizer baseline

Equivalent v0.5 workload, canonical optimizer vs raw lowering:

| Metric | Raw | Optimized | Reduction |
|---|---:|---:|---:|
| CXP1 bytes | 326 | 194 | 40.49% |
| main registers | 26 | 11 | 57.69% |
| VM steps | 46 | 27 | 41.30% |

Result parity: PASS. Capability trace parity: PASS; one Action16 read in both cases.

Optimizer report: constant folds 1; CSE eliminations 2; dead expressions 2; dead literals 4; alias rewrites 2.

Real Fold 8 repeated the parity: battery 67, raw/optimized result 68, one Action16 call each, Android asset size 326 B vs 194 B, summary 4/4, cold launch 307 ms.


## 2026-09-19 Higher IR v0.7 PlanID/cache baseline

Equivalent accepted v0.6 workload:

| Path | Median | Relative to cold compile |
|---|---:|---:|
| cold optimized compile | 1.644 ms | 1.00x |
| warm SourceKey hit | 79.5 us | 20.68x faster |
| direct PlanID lookup | 0.6 us | ~2739x faster |

Optimized package size: 194 B. Estimated in-memory plan record: 853 B.

Real Fold 8 acceptance recomputed the same PlanID on-device, loaded the 194-byte CXP1 once, reused the same cached ByteArray on the second lookup, and executed it twice. Action16 executed twice and both executions returned battery+1, proving the compiler cache does not bypass runtime capability enforcement.

Note: CHA-X/PL already has a bounded per-VM verified-byte cache for immutable CXB/CXM1 execution. v0.8 must reuse that path rather than implement another decode/verify cache.


## 2026-09-19 Higher IR v0.8 Plan Invocation baseline

Pure two-U64 parameter workload, same cached PlanID:

| Path | Median | Relative to cold compile |
|---|---:|---:|
| cold parameterized plan compile | 0.7923 ms | 1.00x |
| direct PlanID lookup | 0.1 us | 7923x faster |
| warm verified invocation | 16.7 us | 47.44x faster |
| PlanID lookup + invocation | 17.3 us | 45.8x faster |

Benchmark package size: 91 B. VM verified-package cache: one miss followed by 42001 hits. Result was 42 for args (20,22).

Real Fold 8 fixture used a 153-byte parameterized plan with two U64 args and Action16. Tight rerun battery 84 before/after: args (200,1) returned 85, args (0,1) returned 84, invalid U64 failed before adapter dispatch, summary 4/4.


## 2026-09-20 Higher IR v0.9 DAG/correlation baseline

Eight independent cached pure invocation nodes:

| Path | Median | P95 |
|---|---:|---:|
| direct sequential loop | 132.9 us | 154.9 us |
| deterministic sequential DAG | 266.9 us | 335.5 us |
| 4-worker ThreadPool experiment | 280.1 us | 368.5 us |

The DAG layer adds validation/correlation overhead (~2.01x vs a bare loop), but the 4-worker ThreadPool was still slower than the deterministic DAG (`0.953x` speedup ratio, i.e. no speedup). Parallel promotion is therefore false for this workload.

The DAG VM reused one verified package entry: one package miss followed by 25,615 hits during the benchmark.

Real Fold 8 acceptance: battery 42 before/after; order a,b,c; results 43,42,44; Action16 exactly 3 calls; cycle and invalid later-node arg rejected without extra/partial calls; summary 5/5; cold launch 256 ms.


## 2026-09-20 Higher IR v1.0 typed dataflow baseline

Eight-node sequential chain, two compiled Plans, same final result 8:

| Path | Median | P95 |
|---|---:|---:|
| literal args at every node | 351.4 us | 436.8 us |
| dependency ResultArg bindings | 344.7 us | 422.9 us |

Result-binding median ratio vs literal path: 0.981. The -6.7 us delta is within normal benchmark variance and does not indicate a meaningful speedup; the important result is that typed result binding introduced no measurable penalty at this scale.

Both paths compiled exactly two Plans. The result-bound VM recorded two package misses and 25,606 hits.

Real Fold 8 acceptance: battery 38 before/after; Action16 source node a=38; downstream result-bound nodes b=40 and c=41; one capability call total; token->u64 mismatch and non-dependency ResultArg rejected without extra calls; summary 4/4; cold launch 315 ms.

## 2026-09-20 Higher IR v1.1 cooperative cancellation baseline

Eight-node pure typed-dataflow workload:

| Path | Median |
|---|---:|
| v1.0 sequential dataflow | 349.5 us |
| v1.1 cooperative, uncancelled | 358.4 us |
| v1.1 cancelled before first node | 158.0 us |

Uncancelled cooperative overhead: 8.9 us, or 2.55%. The VM verified-package cache behavior remained one miss followed by warm hits.

Real Fold 8 acceptance: battery 39 before/after; already-cancelled request Action16=0; between-node cancellation completed only node a (39 -> 40); active node cancelled at CHECKPOINT 123 after one Action16 call with correlated trace; normal cooperative execution preserved v1.0 flow 39 -> 40 -> 42. Cold launch 242 ms.

## 2026-09-20 Higher IR v1.2 per-node grant baseline

The first naive grant implementation recomputed required capabilities by decoding the package repeatedly. On an eight read-node workload it measured:

| Path | Median |
|---|---:|
| v1.1 cooperative | 604.3 us |
| naive v1.2 granted | 4334.6 us |

That ~617.29% overhead was traced to repeated package/registry work, not the grant membership checks themselves.

After adding a requirement cache keyed by PlanID plus canonical registry fingerprint:

| Path | Median |
|---|---:|
| v1.1 cooperative, 8 read nodes | 606.8 us |
| cached v1.2 granted, 8 read nodes | 581.4 us |

The -4.19% sample delta is benchmark variance; the useful conclusion is that cached authority checks introduced no measurable slowdown at this scale. VM package-cache behavior stayed warm.

Real Fold 8 tight acceptance: battery 97 before/after; valid grant source 97 -> a=98 -> b=100, Action16 exactly once. Insufficient battery grant, pure-node overgrant, direct runtime bypass and cancellation-before-first caused zero additional calls. V12_SUMMARY=5/5, launch 200 ms, crash buffer empty.

## 2026-09-20 Higher IR v1.3 side-effect policy metadata baseline

Four side-effect policies are validated across both canonical registries.

| Path | Median |
|---|---:|
| fresh cross-registry policy validation | 522.7 us |
| cached tool-policy lookup | 0.2 us |
| cached CHA-X pair-policy lookup | 0.2 us |

Fresh validation is about 2613x more expensive than cached lookup. Therefore policy coverage is validated when the catalog is constructed, while repeated metadata access uses cached maps. The accepted v1.2 read-execution hot path does not consult the side-effect policy catalog.

Real Fold 8 acceptance: policy count/classes PASS; registered read set count 4 and OPEN_REGISTERED_APP absent; 55-byte side-effect package rejected before adapter dispatch with calls=0; V13_SUMMARY=3/3; cold launch 272 ms; crash buffer empty; no real side effect executed.

## 2026-09-20 Higher IR v1.4 confirmation-requirement baseline

| Path | Median |
|---|---:|
| fresh validated policy load + requirement | 566.1 us |
| cached policy lookup | 0.2 us |
| cached requirement generation | 18.3 us |

Cached requirement generation is ~30.9x faster than reloading/validating policy metadata per request. Cached policy lookup is ~1.1% of requirement-generation median, so canonical typed-argument hashing/serialization dominates the hot-path metadata cost rather than policy lookup.

Fold 8 parity fixture: RequirementID ac5785f14e02ce55b8d89d7b09fa847f0b6b6a57a55cb15fc1b73245a6d5064f; args digest 56b8da2b663c191661beef63e876ad65b5112468303cf1c4c36723fd0961b047; policy fingerprint 8ef5cd2becd26adaedc522fe9c0bb7047774ef36ea853d690e3e987da570b704; changed-argument RequirementID c177fac2a20ec4ede6285d96f0d204ad3e365bd593fb06f043851cfa3949c077. Side-effect execution remained blocked before adapter dispatch.

## 2026-09-20 Higher IR v1.5 typed-specialist baseline

| Path | Median |
|---|---:|
| direct in-memory Memory provider read | 1.7 us |
| cached specialist request + dispatch/result verification | 33.9 us |
| build specialist request + dispatch/result verification | 46.7 us |
| fresh specialist registry + build + dispatch | 251.2 us |

Verified-request/registry caching reduced the cached specialist wrapper from 53.3 us to 33.9 us median (~36% reduction) while preserving fail-closed request tamper detection. The remaining ~32.2 us over direct dictionary read is canonical typed-result/provenance validation and deterministic result hashing; this is the baseline for later specialist backends whose actual compute cost is expected to dominate the wrapper.

Fold 8 parity fixture: Memory request ID 8a9a9ece40a32255d2e96ed7b540fc9c80ec211d4312a2afa902b496970d33fd; result ID e715c619432425e932abca34122ed816d14b412781e8dea5b7b79a5bc763cc53; value Sapporo; provenance memory.local/mem-r1/home; V15 summary 5/5; cold launch 252 ms.

## 2026-09-20 Higher IR v1.6 Z3 specialist baseline

| Path | Median |
|---|---:|
| direct Z3 provider (SAT vector) | 1.2487 ms |
| cached specialist wrapper + Z3 | 1.2418 ms |
| build request + specialist wrapper + Z3 | 1.2505 ms |

The cached wrapper delta versus direct Z3 is within benchmark noise (-0.55% in this run). Building the canonical specialist request added about 8.7 us over the cached-wrapper path. The actual solver dominates total latency, validating the Phase-G common-envelope design.

Reference problem: `sum2_t_10_m_7` -> `sat_x_3_y_7`, Z3 5.1.0. Fold 8 vector parity used request ID af32ba4d5fcd7ed87f66052022cf3de897ba212f0b38500c2c6fa3a7502e1313 and result ID 7cc39d9e1a1b01ecfdabe9f7fea1d85a4f119f7b483d73e88a84688be5f443f2; V16 summary 5/5, cold launch 225 ms.

## 2026-09-20 Higher IR v1.7 SymPy specialist baseline

| Path | Median |
|---|---:|
| direct SymPy provider | 2.7183 ms |
| cached specialist wrapper + SymPy | 2.8128 ms |

Generic specialist wrapping adds 94.5 us / 3.48% median overhead relative to the actual symbolic operation. Fold 8 vector parity: request ID 94c90d32177edb1a50adea46f044ff15a72306f03a9ba341733840b7917f19cf; result ID 09afe5c9b8e9bc70945138ef1d0d082693ce8f6927813dd3d8da53c980349a9e; value lin_c_5_k_4_v_29; V17 summary 5/5; cold launch 310 ms.

## 2026-09-20 Higher IR v1.8 OR-Tools specialist baseline

| Path | Median |
|---|---:|
| direct OR-Tools CP-SAT provider | 0.5994 ms |
| cached specialist wrapper + OR-Tools | 0.6708 ms |

Generic specialist wrapping adds 71.4 us / 11.91% median overhead relative to the tiny two-item CP-SAT optimization. This is still sub-millisecond end-to-end for the bootstrap vector; larger real optimization jobs should make the fixed wrapper share proportionally smaller.

Fold 8 vector parity: request ID 306e172c8f3bb1d53938c9a9da1f56294d3393035e13faf5b29c19b4a67300b5; result ID 07fb7fd3f11b5fe6982db3a033d624d1bf3aee2cbfcb5f97e0aa4bb2b7086d6a; optimal value token opt_x1_1_x2_0_value_8_weight_5; V18 summary 5/5; cold launch 274 ms.

## 2026-09-20 Higher IR v1.9 Python pure-specialist baseline

| Path | Median |
|---|---:|
| direct Python clamp | 3.0 us |
| cached specialist clamp | 42.9 us |
| direct Python sort4 | 8.4 us |
| cached specialist sort4 | 44.2 us |

The generic specialist contract adds ~39.9 us for clamp and ~35.8 us for sort4. Because these pure functions are intentionally tiny, the fixed verification/provenance/hash cost dominates their runtime. Absolute latency remains sub-0.05 ms.

Fold 8 parity: clamp request/result IDs aafe6a132f5dda2e58b791af4eef7213ab9b912e8fce0f2abf253dec1d900b60 / 8c7487b8b454d19417866c76b344592ec159ebf0772619025f028e665c4ebad5; sort request/result IDs b6fc5a2b189e35eecc085ca0ee7a57c90d20fc3cb13f3a30238b0aa76ac31557 / 81718bf0dfe06f3d8ab0296f1de0a00d1a9b2377a08ab642117385f36feac9a3; V19 summary 6/6; cold launch 296 ms.

## 2026-09-20 Higher IR v2.0 Verifier/Judge baseline

| Path | Median |
|---|---:|
| direct range verifier | 5.0 us |
| cached specialist range | 40.7 us |
| direct 3-candidate judge | 6.8 us |
| cached specialist judge | 43.6 us |

Generic specialist wrapping adds 35.7-36.8 us absolute. The bounded judge itself is single-digit microseconds, suitable for repeated deterministic playtest/patch acceptance checks.

Fold 8 parity: range request/result IDs fca06338455efe7f5276a4bbbd07a01f0543a76fcda97bea5258e1c3cda46a25 / 9a004a82acb310305df4033dc1115f8bb77500c9ced8ed50e4c9f91e05a4905f; judge IDs 33265b5f60e5a32bc3ea85e2a7cdc3041ada46e58587ff6ff52f671a6fa10159 / f9ab8091775df287ab4dd8cea2d155de468087d5810fac4c202384836de8c37d; V20 summary 8/8; cold launch 283 ms.
