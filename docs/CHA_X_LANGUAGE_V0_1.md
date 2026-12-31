# CHA-X/PL v0.1 — Machine-First Programming Language

Updated: 2026-09-18 JST
Status: DRAFT BOOTSTRAP / NOT DEPLOYED

## 1. Purpose

CHA-X/PL is a new machine-first programming-language layer for AI-generated applications, games, agents and automation. Human readability is explicitly not a design goal.

It does not replace deployed CHA-X/2 or draft CHA-X/3. Existing CHA-X remains the small typed semantic/execution IR and capability boundary. CHA-X/PL compiles down to that boundary whenever code touches Android, PC, GitHub, ADB, SSH, Tasker, Quantum or other external capabilities.

Canonical layering:

Human intent -> Reasoner/Planner -> CHA-X/PL program IR -> verified CHA-X bytecode -> interpreter or AOT backend -> typed CHA-X capability calls -> Validator/Router/Executor -> result verifier

## 2. Design goals

1. Machine/AI generation first; no requirement for friendly source syntax.
2. Low parse overhead and deterministic validation.
3. Compact code and transport representation.
4. Fast bootstrap interpreter, with AOT/native compilation as the performance target.
5. General computation is allowed inside the program sandbox.
6. External authority remains capability-based and default-deny.
7. Existing production CHA-X protocol remains small and stable.
8. Every optimization is benchmark-gated.

## 3. Non-goals

- Replacing the existing CHA-X semantic/execution IR.
- Making models emit arbitrary shell, PowerShell, ADB or SSH strings.
- Sacrificing validation for speed.
- Requiring a human-readable syntax.
- Claiming binary is faster without measurement.

## 4. Representation layers

### 4.1 Program IR

A typed graph/register representation produced by an AI compiler or deterministic frontend. JSON may be used only for debug/tests; it is not the normative source language.

### 4.2 Verified bytecode

Canonical v0.1 bytecode magic: `CXB1`.

Bootstrap encoding:

- 4 bytes magic: CXB1
- 1 byte bytecode version
- 1 byte register count
- ULEB128 instruction count
- instruction stream: 1 byte opcode, 1 byte operand count, ULEB128 operands

This bootstrap format is intentionally simple. A sectioned/packed encoding may replace it only after benchmarks and conformance tests.

### 4.3 CXM1 module container

`CXM1` is the v0.1 deterministic multi-function container. Each function carries a declared argument count and a verified `CXB1` body. Function entries are serialized in ascending function-ID order. `CALL` copies the declared argument window into callee registers starting at `r0`; `RET` copies one return value into the caller destination register. The reference VM enforces both a shared step budget and bounded call depth.

The machine-readable module definition is `fold-localai/spec/chax_pl_module_v0_1.json`.

### 4.4 Execution backends

- Reference interpreter: correctness, tests, deterministic replay.
- Android backend: future AOT lowering to DEX/JVM/native pieces as appropriate.
- Native backend: future Rust/C++/LLVM-style AOT path for compute-heavy code.
- App/game backends may lower UI/rendering declarations to platform-native frameworks while keeping logic in CHA-X/PL IR.

## 5. v0.1 execution model

Register-based VM, maximum 255 registers in bootstrap format.

Core value classes:

- unsigned/integer scalar
- floating scalar (reserved for next opcode tranche)
- boolean
- bytes/string via future constant-pool section
- opaque handle
- result/status handle

v0.1 starts deliberately small. Heap objects, GC, async DAG scheduling and vector/SIMD opcodes are later extensions.

## 6. v0.1 opcode families

- `0x00-0x0F` core/move/constants
- `0x10-0x1F` integer/compare
- `0x20-0x2F` control flow
- `0x30-0x3F` capability/verification/checkpoint/trap
- `0x40-0x7F` reserved
- `0x80-0xFF` future extension space

Initial opcodes are defined normatively in `fold-localai/spec/chax_pl_isa_v0_1.json`.

## 7. Capability boundary

`CAP_CALL` is the only v0.1 instruction that can cross from pure program execution into an external Fold LocalAI capability.

Semantic operands:

`dst, namespace, action_id, arg_base, argc`

Rules:

- namespace/action must exist in the generated/loaded CHA-X capability registry;
- arguments are registers containing values matching the action schema;
- raw executable command strings are not a capability;
- backend fallback may change transport but not authority;
- ToolResultVerifier remains authoritative for tool results.

Therefore a CHA-X/PL game or app may perform arbitrary local arithmetic/control flow, but `delete file`, `open app`, `read battery`, `GitHub write`, etc. are still explicit capabilities.

## 8. Safety and verifier invariants

Before execution:

- magic/version valid
- opcode known
- operand count exact
- register references in range
- branch targets in range
- capability pair allowlisted
- capability argument window in range
- unknown opcode/action fails closed

Future typed verifier stages add type-flow, function signatures, constant-pool bounds, effect classes and resource limits.

## 9. Performance strategy

Do not optimize for short-looking text. Optimize the full path:

- deterministic AI -> IR mapping where possible
- minimal generated tokens
- no natural-language machine hops
- register bytecode to reduce dispatch count
- cached verified modules
- direct typed capability calls
- interpreter only for bootstrap/debug
- AOT for hot/app/game production code
- optional binary/shared-memory transport only after profiling

An LLM should not be forced to emit raw opaque bytes unless tokenizer/decoding benchmarks prove that path wins. The compiler may map compact model tokens or structured IR to CXB bytecode deterministically.

## 10. App/game path

Target architecture:

AI plan -> CHA-X/PL logic IR + declarative app/game graph -> compiler -> platform backend -> APK/native assets

CHA-X/PL owns logic, state, capability calls and verification. Rendering/UI/physics may initially target mature platform engines/frameworks rather than being reimplemented.

## 11. Local-LLM path

CHA-X/PL may describe model pipelines, tool graphs and training/inference orchestration, but model weights are not magically created by the language. Training/inference engines remain specialized backends.

## 12. Bootstrap implementation

`fold-localai/tools/chax_pl_bytecode.py` is the reference v0.1 bytecode codec/verifier. `fold-localai/tools/chax_pl_capabilities.py` derives authority directly from the existing CHA-X/3 registry, and `fold-localai/tools/chax_pl_compiler.py` deterministically lowers machine Program IR into CXB bytecode.

Reference VM/module implementation: `fold-localai/tools/chax_pl_vm.py` and `fold-localai/tools/chax_pl_module.py`.

Bootstrap acceptance:

- minimal program round-trips encode -> decode;
- malformed/unknown opcode is rejected;
- invalid branch target is rejected;
- non-allowlisted capability is rejected;
- allowlisted capability program validates;
- machine Program IR compiles to byte-identical canonical CXB fixtures;
- capability bindings are sourced from `chax_v3_registry.json`, not duplicated in the compiler;
- CXM1 modules deterministically encode/decode multiple functions;
- CALL/RET executes with validated function IDs/argument counts and bounded stack depth;
- capability calls inside functions preserve the same default-deny boundary.

## 13. Compatibility with existing CHA-X decision

The 2026-09-15 rule that core CHA-X must stay small remains valid. It applies to the semantic/execution IR and wire protocol. CHA-X/PL is a separate compiler/program layer above it. This separation is mandatory.

## 14. Next milestones

1. Freeze v0.1 bootstrap ISA and tests.
2. Generate capability bindings from `chax_v3_registry.json` instead of duplicating IDs.
3. Add typed functions, constants and module sections.
4. Add a deterministic Program IR -> CXB compiler.
5. Benchmark interpreter vs AOT candidate.
6. Build first tiny Android app generated from CHA-X/PL.
7. Add game-oriented scene/state opcodes only if backend abstraction proves useful.
8. Add AI/model orchestration opcodes only after the core verifier remains stable.


### 4.5 CXD1 typed data and CXP1 package

`CXD1` is the additive typed constant-data encoding for U64, I64, BOOL, UTF8 and BYTES values. `CXP1` binds one verified `CXM1` module and one verified `CXD1` pool without changing CXB1/CXM1 encodings. `LOAD_CONST(dst, constant_id)` is valid only when executed through a package containing that ID; raw CXB/CXM execution traps on LOAD_CONST.

Machine-readable definitions:

- `fold-localai/spec/chax_pl_data_v0_1.json`
- `fold-localai/spec/chax_pl_package_v0_1.json`

The reference implementation includes `chax_pl_data.py`, `chax_pl_package.py`, PackageIR compiler lowering, package caching and conformance tests.


## 15. Android backend proof

The first isolated Android backend is implemented as `chax_pl_android_backend.py` with machine-readable scope in `spec/chax_app_v0_1.json`.

Bootstrap contract:

- input: pure CXP1 only;
- app name/title: UTF8 constants from CXD1;
- body: pure CXP1 entry-function UTF8 return value;
- output: deterministic Gradle/Manifest/Jetpack Compose source tree;
- authority: empty capability allowlist, so CAP_CALL is rejected;
- verified real build: Gradle `:app:assembleDebug` PASS on Windows.

This is a source-generation backend, not yet an Android CHA-X runtime. The next step is to port the pure decoder/verifier/VM subset on-device and execute embedded CXP1 at runtime before enabling any real capabilities.


## 16. Android runtime and capability bootstrap

The Android backend now includes an on-device Kotlin decoder/verifier/VM for embedded CXP1 assets. The same CXP1 semantics have been checked against the Python reference VM and real Galaxy Z Fold 8 execution.

Authority modes:

- **pure mode**: no adapter supplied; `CAP_CALL` / `VERIFY` are forbidden and fail closed;
- **capability mode**: an explicit host-supplied adapter is required; action metadata and result contracts are generated from canonical CHA-X v3 registry data.

Bootstrap Android capability rules:

- action must exist in the generated registry contract map;
- `effect` must be `read`;
- a result contract must exist;
- argc must satisfy the registry contract;
- result code/confidence/delta keys must satisfy the registry result contract;
- unknown or unsupported argument types fail closed;
- side-effect capabilities are not enabled by this bootstrap.

Real-device accepted examples:

- Action16 `DEVICE_BASIC_STATE_READ`: BatteryManager-backed read, registry-verified result;
- Action17 `DISPLAY_STATE_READ`: DisplayManager/default-display read, registry-verified result.

The adapter-less negative suite was re-run after capability support and remained 8/8 fail-closed. Current full CHA-X/PL test discovery is 68/68 PASS.


## 17. Android typed capability arguments

Android capability mode now supports the registry argument types `device_id` and `registered_app_id` using the canonical CHA-X SAFE_TOKEN rule `^[-A-Za-z0-9._:+]{1,48}$`. The Android rule is parity-tested against the CHA-X v3 conformance implementation.

Validation order is normative for the bootstrap:

1. decode and structural verification;
2. registry action/effect/result-contract lookup;
3. argc/schema/type-name validation;
4. runtime argument value validation;
5. explicit adapter dispatch;
6. adapter result identity validation;
7. `VERIFY` result-code/confidence/delta-key/delta-value contract validation.

Unknown argument types fail closed. Delta string values also use SAFE_TOKEN. Most importantly, typed arguments do not grant authority: registry-valid Action01 `OPEN_REGISTERED_APP` remains rejected by the Android bootstrap because its effect is `side_effect`.

Real Fold 8 isolated conformance: valid typed arg dispatch, invalid arg pre-dispatch rejection, invalid delta post-dispatch rejection and side-effect pre-dispatch rejection all passed in one process with `TYPED_SUMMARY=4/4;calls=2`. Current full CHA-X/PL test discovery is 73/73 PASS.


## 18. Capability result access

CHA-X/PL exposes verified capability results to program logic through three v0.1 instructions:

- `RESULT_CODE(dst, result)` -> integer result code;
- `RESULT_CONFIDENCE(dst, result)` -> integer confidence;
- `RESULT_DELTA_GET(dst, result, constant_id)` -> value for a UTF8 constant-pool delta key.

`RESULT_DELTA_GET` requires CXP1, a UTF8 key constant, a `CapabilityResult`, and a present key; all failures are closed/trapped. Android and Python implementations now both execute these instructions. Real Fold 8 acceptance used Action16 and required code `0` plus confidence `255` before extracting `bat`; the extracted value matched independent device ground truth (`79`).

Current full CHA-X/PL test discovery: **76/76 PASS**. Before further ISA expansion, Python Reference VM full result-contract VERIFY semantics must be brought to parity with the stricter Android runtime implementation.


## 19. VERIFY semantics

`VERIFY(result)` validates that a capability result conforms to the canonical registry contract; it does **not** require the result code to be success/zero.

Validation includes result identity, allowed result code, exact confidence, allowed delta keys, required and forbidden keys, and SAFE_TOKEN delta values. Therefore a registry-valid failure can pass VERIFY and be handled using `RESULT_CODE`.

Python and Android runtimes now share this semantic rule. Real Fold 8 conformance covered six cases (success, valid failure, bad confidence, missing required key, forbidden failure delta and identity mismatch) with `VERIFY_SUMMARY=6/6`. Current full CHA-X/PL discovery is **82/82 PASS**.


## 20. SAFE_TOKEN scalar operations

Two v0.1 scalar instructions let capability-derived tokens participate in deterministic program logic without host round-trips:

- `TOKEN_EQ(dst, lhs, rhs)` requires both operands to satisfy the canonical SAFE_TOKEN rule and writes integer `1` when equal, else `0`.
- `TOKEN_TO_U64(dst, src)` requires a canonical ASCII decimal SAFE_TOKEN (`0` or a non-zero digit followed by digits, no leading zero) whose numeric value is <= `2^64-1`; it writes the U64 integer or traps.

Python and Android implementations use identical fail-closed semantics. Real Fold 8 acceptance used an Action16 battery value and Action17 display state: battery token `78` converted to U64 78 and passed a `<101` guard; display token `OFF` compared against `ON` and produced 0, matching independent ground truth. Current full CHA-X/PL discovery is **90/90 PASS**.

Further expressiveness should preferably be implemented as compiler/higher-IR lowering into the stable small opcode set rather than continually expanding the VM ISA.


## 21. Higher IR v0.1

`fold-localai/spec/chax_pl_hir_v0_1.json` defines the first machine-first Higher IR node family. `VERIFIED_READ` lowers a registry-authorized read capability into stable v0.1 bytecode without introducing new opcodes or authority.

Lowering semantics include CAP_CALL, registry VERIFY, explicit zero-result guard/TRAP before delta access, RESULT_DELTA_GET, optional SAFE_TOKEN/U64 conversion and predicate lowering, then RET.

Promotion evidence:

- full CHA-X/PL discovery: 102/102 PASS;
- canonical Action16 predicate fixture: byte-identical 88-byte CXP1 versus manual PackageIR;
- real Fold 8: HIR battery `71` and display `ON` matched independent before/after ground truth;
- no new opcode or capability authority was introduced.

Future HIR work should add structured composition/control nodes first. ISA growth remains exceptional and benchmark/conformance-gated.


## 22. Higher IR v0.2 READ_LOGIC

`READ_LOGIC` composes one to 64 boolean `VERIFIED_READ` predicates using `all` or `any`. Children lower to private functions; the entry function performs deterministic short-circuit control with only CALL/JMP_IF/U64_CONST/RET.

Reference and Android evidence:

- full CHA-X/PL discovery: 114/114 PASS;
- `all_true`: result 1, two child capability calls;
- `all_short`: result 0, exactly one child call;
- `any_short`: result 1, exactly one child call;
- real Fold 8 summary: 3/3 PASS, battery 70% before/after, no FATAL.

The node family is bootstrap-accepted but not production-deployed. Further expressiveness should be added above this level through general structured HIR before VM ISA growth is considered.


## 23. Higher IR v0.3 structured program

v0.3 adds compiler-level names and structured conditional return while preserving the stable runtime ISA. `NAMED_READ(name, VERIFIED_READ)` binds one read result; `STRUCTURED_PROGRAM` evaluates one to 64 bindings once in source order, requires a boolean named condition, and returns either a typed then-name or else-name selected by JMP_IF.

Evidence:

- full CHA-X/PL discovery: 127/127 PASS;
- real Fold 8 true branch: display ON, call order 16,17,16;
- real Fold 8 false branch: battery 80, call order 16,17,16;
- ground truth remained battery 80 / display ON before and after;
- no new VM opcode or capability authority.

The next layer should introduce pure named expressions so one acquired value can be reused across multiple comparisons and logic operations without repeating capability calls.

## 24. Higher IR v0.4 pure named expressions

v0.4 introduces pure expressions over named scalar values acquired once. COMPARE supports token/U64 equality and U64 less-than with literal or previously named RHS values. BOOL_EXPR supports all, any and not. Conditional return selects an already-computed named value.

The compiler keeps capability reads in private VERIFIED_READ functions and evaluates all pure expressions in the entry function using existing scalar/control opcodes. A named read is therefore reusable without another capability call.

Promotion evidence: full CHA-X/PL discovery 143/143 PASS; real Fold 8 battery/display values matched independent ground truth with exactly one Action16 or Action17 call per program; no FATAL; fixture removed; production unchanged.

Next: pure named literals and U64 arithmetic lowered into the existing arithmetic ISA after numeric semantics are explicitly frozen.

## 25. Higher IR v0.5 pure named arithmetic and literals

v0.5 adds typed NAMED_LITERAL values (u64 and SAFE_TOKEN token) plus U64 ARITH nodes for add/sub/mul/div. Arithmetic composes with v0.4 comparison/boolean expressions and reuses one acquired named value without another capability call.

U64 semantics are normative: range 0..2^64-1; add/mul overflow and sub underflow trap; named divisor zero traps; literal divisor zero is rejected before emission. Lowering uses only the existing U64_CONST/LOAD_CONST/I64_ADD/I64_SUB/I64_MUL/I64_DIV plus existing compare/control/TRAP instructions.

Promotion evidence: full CHA-X/PL discovery 163/163 PASS; real Fold 8 battery 65 produced result 66 from one Action16 call while the same value fed add/sub/mul/div and boolean checks; pure literals produced 42; overflow/divzero guards trapped as specified; no FATAL; fixture removed; production unchanged.

Next: a compiler optimizer for this pure named-expression DAG, with measurable byte/register/step reductions and strict semantic/capability-trace parity.

## 26. Higher IR v0.6 canonical optimizer

v0.6 optimizes the accepted pure named-expression DAG before lowering. It performs typed dependency analysis, safe constant folding, CSE, alias propagation, dead total-expression elimination and dead literal elimination while preserving capability-read order, VERIFY behavior and arithmetic traps.

Promotion evidence: 176/176 PASS; Reference VM result/capability-trace parity; CXP1 326 B -> 194 B, registers 26 -> 11, steps 46 -> 27; real Fold 8 RAW/OPT both returned battery+1 with one Action16 call and size parity evidence, no FATAL, fixture removed.

Next: stable canonical PlanID plus compiled-plan cache keyed by optimized CXP1 and compatibility metadata, without bypassing runtime capability validation.


## 27. Higher IR v0.7 canonical PlanID and compiled-plan cache

v0.7 introduces two deterministic identities above optimized CXP1. SourceKey hashes canonical HIR plus compatibility metadata and is used to find an already compiled plan. PlanID hashes the optimized CXP1 plus the same compatibility metadata and is the stable executable-plan identity.

Compatibility includes language/compiler/optimizer schema versions, CXP/CXM/CXB/CXD versions and a canonical registry SHA-256. Formatting-only registry changes do not rekey the plan; semantic registry changes do. Warm SourceKey hits return byte-identical optimized CXP1 without rerunning validation/lowering/optimization.

Promotion evidence: 192/192 PASS; cold compile median 1.644 ms; warm SourceKey hit 79.5 us; direct PlanID lookup 0.6 us; real Fold 8 PlanID recomputation PASS, one cache load, same cached ByteArray on second lookup, two executions with two Action16 calls, summary 3/3, no FATAL, fixture removed.

Next: Plan Invocation ABI with typed runtime parameters so a single cached PlanID can be reused across varying input data while keeping capability authority unchanged.


## 28. Higher IR v0.8 Plan Invocation ABI

v0.8 introduces `PARAM(name, u64|token)` and parameterized entry execution without changing CXP1/CXM1/CXB1 formats. Parameters occupy entry registers in source order; reads/literals/expressions then lower through the existing ISA. Legacy execute APIs still require entry arg_count=0, while explicit invoke APIs validate schema/count/type/range and populate entry registers before execution.

Invocation schema is canonical and participates in v0.8 PlanID identity; argument values do not. This allows the same cached PlanID to run many input sets without recompilation. The existing verified-package LRU is reused with a schema-sensitive key.

Promotion evidence: 209/209 PASS; cold compile 0.7923 ms vs lookup+warm invoke 17.3 us; real Fold 8 one PlanID accepted two different argument sets with one Action16 call per execution and rejected an invalid U64 before adapter dispatch; summary 4/4, no FATAL, fixture removed.

Next: Plan Invocation Envelope + deterministic DAG/correlation metadata, aligned with roadmap Phase E; real parallel execution remains benchmark-gated.


## 29. Higher IR v0.9 deterministic Plan Invocation DAG

v0.9 wraps accepted v0.8 PlanID+typed invocation in a deterministic envelope with request IDs, optional parent request ID, node IDs, dependency IDs and correlated results/capability traces. Envelope identity canonicalizes node and dependency order.

All nodes are preflight-validated before execution begins. Duplicate/self/unknown dependencies, cycles, unknown PlanID and invalid typed args reject the whole envelope before any capability call. Scheduling is topological with lexical node-ID tie break. v0.9 remains sequential because the local 8-node ThreadPool experiment was slower than deterministic sequential DAG execution.

Promotion evidence: 232/232 PASS; direct 8-node sequential median 132.9 us, DAG 266.9 us, 4-worker ThreadPool 280.1 us; real Fold 8 order a,b,c with three correlated Action16 reads, cycle and late invalid-arg whole-envelope rejection, summary 5/5, no FATAL, fixture removed.

Next: v1.0 Typed DAG Result Bindings. A downstream arg may explicitly reference a declared dependency result, with static type compatibility and fail-closed reference validation before execution.


## 30. Higher IR v1.0 Typed DAG Result Bindings

v1.0 upgrades v0.9 dependency ordering into typed dataflow. A node arg may be a literal or `ResultArg(node_id)`. Result references are limited to direct declared dependencies and are type-checked against the destination invocation schema before execution.

Each compiler-produced typed Plan carries a validated result_kind derived from its parameterized HIR branch result type. Actual VM return values are revalidated against that result_kind before they can be injected downstream. This prevents metadata drift from silently crossing type boundaries.

Promotion evidence: 253/253 PASS; eight-node literal-chain median 351.4 us vs result-bound 344.7 us; real Fold 8 Action16 source value 38 flowed a=38 -> b=40 -> c=41 with one capability call total, while token->u64 and non-dependency references failed in preflight; summary 4/4, no FATAL, fixture removed.

Next: v1.1 Cooperative Cancellation using node-boundary checks plus existing CHECKPOINT semantics. Deadline/priority stay benchmark-gated.

## 31. Higher IR v1.1 Cooperative Cancellation

v1.1 adds a cancellation control object above typed DAG dataflow without adding a VM opcode. The executor checks cancellation before each node and wraps the existing CHECKPOINT opcode with cancellation-aware callbacks. A cancellation result carries cancellation ID, request ID, node ID, checkpoint ID when applicable, reason and the completed-node set.

The generated Android VM adds an optional checkpoint callback with a null default, so legacy execute/invoke paths remain compatible. The generated dataflow runtime adds executeCooperative() while leaving the accepted v1.0 execute() path unchanged.

Promotion evidence: 268/268 PASS; eight-node uncancelled overhead was 2.55%; real Fold 8 acceptance proved before-first zero-call cancellation, between-node cancellation, CHECKPOINT 123 active-node cancellation with trace correlation, and unchanged uncancelled dataflow; summary 4/4, no FATAL, fixture removed.

Next: v1.2 per-node capability grants / authority attenuation. Authority remains external execution context, not program semantics.

## 32. Higher IR v1.2 Per-Node Capability Grants

v1.2 adds per-node read-authority attenuation above accepted v1.1 cooperative dataflow. Required capabilities are derived directly from verified CXP1 CAP_CALL instructions. Each node supplies an explicit external grant, and whole-envelope preflight requires required(node) subset_of grant(node) subset_of canonical registry read capabilities. Pure nodes require an empty grant.

Authority is checked twice by design: once before any node begins, then again at each CAP_CALL through a node-scoped grant-enforcing adapter. An ungranted, unknown or non-read call is rejected before delegate adapter dispatch. Grant values do not participate in PlanID, invocation schema, dataflow identity or cancellation identity.

Required-set derivation is cached by PlanID plus canonical registry fingerprint. The initial uncached prototype exposed repeated decode cost; the cached implementation removed that overhead while preserving deterministic authority derivation.

Promotion evidence: 286/286 PASS; cached 8-read-node benchmark v1.1 606.8 us vs v1.2 581.4 us median; real Fold 8 battery 97 before/after, valid read grant 97 -> 98 -> 100 with one Action16, insufficient grant/pure overgrant/runtime bypass/cancel-before-first all without extra calls, summary 5/5, no FATAL, fixture removed.

Next: v1.3 Explicit Side-Effect Class Taxonomy / Confirmation Metadata. Classification is metadata only; side-effect CAP_CALL execution remains forbidden.

## 33. Higher IR v1.3 Explicit Side-Effect Class Taxonomy

v1.3 adds classification and confirmation metadata for registry-known side effects without adding executable side-effect authority. The metadata lives in a separate canonical policy registry so semantic CHA-X registry compatibility and existing PlanIDs remain stable.

Accepted classes are reversible_low, external_commit, destructive and hardware_cost. Current policies classify registered app open as reversible_low, Tasker task dispatch as external_commit, registered PowerShell execution as destructive, and real-QPU execution as hardware_cost. Every policy requires confirmation metadata.

Cross-registry validation guarantees complete side-effect coverage across the CHA-X v3 and Unified Tool registries and forbids policy entries from targeting reads. Python and generated Android runtimes remain read-only bootstrap executors and reject registry-known non-read CAP_CALL before adapter dispatch.

Promotion evidence: 304/304 PASS; fresh metadata validation 522.7 us median; cached policy lookup 0.2 us; real Fold 8 policy/readset/rejection summary 3/3 with side-effect adapter calls=0, no FATAL, fixture removed and zero real side effects.

Next: v1.4 Canonical Confirmation Requirement Envelope. It will produce deterministic confirmation-request metadata only; approval consumption/execution remains disabled.

## 34. Higher IR v1.4 Canonical Confirmation Requirement Envelope

v1.4 derives deterministic confirmation-requirement metadata from registry-known side-effect requests while keeping side-effect execution disabled. A requirement carries request/node correlation, canonical tool/CHA-X identity, v1.3 side-effect class, confirmation=required, SHA-256 of canonical typed arguments, the canonical policy fingerprint and its own deterministic RequirementID.

Typed argument canonicalization uses ordered u64/token values. Changing an argument changes the argument digest and RequirementID but does not alter PlanID, dataflow or cancellation identity. Read and unknown capabilities cannot produce requirements.

Promotion evidence: 324/324 PASS; cached requirement generation 18.3 us median versus 566.1 us with fresh policy load; Android/Fold 8 reproduced Python hashes exactly; read generation and side-effect execution both remained zero-call fail-closed; V14 summary 4/4; no FATAL; fixture removed; zero real side effects.

Next: v1.5 Typed Specialist Contract Foundation + Memory Read Provider, providing one typed internal contract for Phase G specialist engines.

## 35. Higher IR v1.5 Typed Specialist Contract Foundation

v1.5 begins roadmap Phase G with one deterministic typed specialist boundary. Requests carry correlation request ID, node ID, specialist/operation IDs and typed inputs. Results carry the bound specialist request ID, typed result kind/value, provenance (source ID, source revision, record ID), verifier status and a deterministic ResultID.

Bootstrap registry entries are `memory.read_token(key:token)->token` with read-only authority and `mock.echo_u64(value:u64)->u64` with pure authority. The mock provider demonstrates that the envelope is generic rather than Memory-specific. Inputs fail closed before provider dispatch; outputs/provenance fail closed before acceptance. Memory exposes no write operation and specialist contracts add no shell/network/file/side-effect authority.

Promotion evidence: 346/346 PASS; after verified-request caching direct Memory read was 1.7 us median, cached specialist wrapper 33.9 us, request-build+execute 46.7 us and fresh-registry+build+execute 251.2 us. Real Fold 8 reproduced Python request ID `8a9a9ece40a32255d2e96ed7b540fc9c80ec211d4312a2afa902b496970d33fd` and result ID `e715c619432425e932abca34122ed816d14b412781e8dea5b7b79a5bc763cc53`, returned `Sapporo` with verified Memory provenance, and passed all fail-closed cases in `V15_SUMMARY=5/5`.

Next: v1.6 Typed Z3 Solver Provider on the same generic specialist contract.

## 36. Higher IR v1.6 Typed Z3 Solver Provider

v1.6 adds the first non-Memory Phase-G compute specialist using the generic v1.5 request/result/provenance contract. The registry-known operation is `z3.solve_sum2_token(problem:token)->token` with pure authority.

The bootstrap grammar is deliberately bounded: `sum2_t_<target>_m_<max>` describes nonnegative integers x/y constrained by x+y=target and x,y<=max, with target/max <= 65535. Arbitrary SMT-LIB and executable expressions are not accepted. Z3 Optimize deterministically minimizes x then y, uses a 100 ms timeout and has its model independently rechecked before the verified result is returned.

Promotion evidence: dedicated Z3 venv 363/363 PASS; `sum2_t_10_m_7 -> sat_x_3_y_7`, `sum2_t_15_m_7 -> unsat`; malformed/bound-exceeded inputs stop with solver_calls=0. Direct Z3 median 1.2487 ms vs cached wrapper 1.2418 ms and request-build+wrapper 1.2505 ms, so wrapper cost is within noise. Fold 8 vector parity reproduced request ID `af32ba4d5fcd7ed87f66052022cf3de897ba212f0b38500c2c6fa3a7502e1313` and result ID `7cc39d9e1a1b01ecfdabe9f7fea1d85a4f119f7b483d73e88a84688be5f443f2`, V16 summary 5/5.

Next: v1.7 Typed SymPy Algebra Provider on the same generic specialist boundary.

## 37. Higher IR v1.7 Typed SymPy Algebra Provider

v1.7 adds SymPy as a registry-known pure specialist using the unchanged typed specialist request/result/provenance envelope. Bootstrap input is the bounded token `lin2_a_<a>_b_<b>_c_<c>_x_<n>`; no arbitrary Python expression, eval or sympify text is accepted.

The provider builds `a*x+b*x+c` with SymPy objects, simplifies and evaluates it, then independently verifies coefficient/constant/value using normal integer arithmetic before returning a deterministic token such as `lin_c_5_k_4_v_29`. Provenance binds `sympy.local`, SymPy version and problem identity.

Promotion evidence: 379/379 PASS; direct SymPy 2.7183 ms median, specialist wrapper 2.8128 ms; Fold 8 request/result hash parity and V17 summary 5/5; malformed/unknown/cancel paths remained fail-closed; no production authority expansion.

Next: v1.8 Typed OR-Tools Optimization Provider.

## 38. Higher IR v1.8 Typed OR-Tools Optimization Provider

v1.8 adds OR-Tools as a registry-known pure specialist using the unchanged typed specialist request/result/provenance envelope. Bootstrap input is a bounded exact-cardinality two-item knapsack token; no arbitrary solver model or executable expression is accepted.

CP-SAT runs deterministically with one worker and fixed seed. The optimization objective maximizes item value with a secondary deterministic tie-break, and the returned result is independently verified by enumerating all four binary assignments before a `verified` specialist result is emitted. Deterministic outputs include an optimal token such as `opt_x1_1_x2_0_value_8_weight_5` and `infeasible`.

Promotion evidence: 397/397 PASS; direct OR-Tools 0.5994 ms median, specialist wrapper 0.6708 ms; Fold 8 request/result hash parity and V18 summary 5/5; malformed/unknown/cancel paths remained fail-closed; no production authority expansion.

Next: v1.9 Typed Python Pure-Compute Provider with only registry-known pure functions. Long-term Game Runtime work may consume OR-Tools through this specialist contract for bounded level/resource optimization.

## 39. Higher IR v1.9 Typed Python Pure-Compute Provider

v1.9 adds a deliberately non-general Python specialist. The only bootstrap operations are registry-known pure helpers: `clamp_u64` for bounded numeric parameters and `sort4_token` for deterministic four-value canonicalization. There is no user/model-supplied Python source and no eval/exec/compile/import/file/network/subprocess authority.

The provider rejects malformed or out-of-bound inputs before function invocation and returns deterministic typed results with `python.pure` provenance. Source AST conformance asserts that forbidden dynamic-code and IO calls are absent.

Promotion evidence: 416/416 PASS; direct clamp 3.0 us median vs specialist-wrapped 42.9 us, direct sort4 8.4 us vs specialist-wrapped 44.2 us; Fold 8 canonical request/result parity and V19 summary 6/6; no production authority expansion.

Game Runtime reuse: these helpers may sanitize generated movement/difficulty parameters and canonicalize small numeric sets before typed Game HIR emission. They do not constitute a game scripting language.

Next: v2.0 Typed Verifier/Judge Provider.

## 40. Higher IR v2.0 Typed Verifier/Judge Provider

v2.0 adds a pure deterministic verification layer to the specialist system. `assert_range_token` checks bounded numeric invariants and returns pass/fail. `judge_min3_token` selects the minimum eligible score from three candidates, uses an explicit lowest-index tie-break, and returns reject if none meet the cap.

No free-form LLM judgment, prose parsing or executable input is accepted. Malformed and out-of-bound evidence fails before judge execution. Provenance binds the exact evidence token and verifier revision.

Promotion evidence: 436/436 PASS; direct range/judge 5.0/6.8 us medians, specialist-wrapped 40.7/43.6 us; Fold 8 canonical request/result parity and V20 summary 8/8; no production authority expansion.

Game Runtime reuse: bounded playtest telemetry can be gated by range checks and bounded candidate patches can be selected/rejected deterministically through judge_min3.

Next: v2.1 Typed Quantum Router Decision Provider.

## 41. Higher IR v2.1 Typed Quantum Router Decision Provider

v2.1 adds a pure deterministic Quantum Router specialist on the unchanged typed specialist contract. `route_workload_token` accepts only bounded canonical evidence and returns exactly `classical`, `quantum_candidate`, or `fallback`. The router has no QPU submission, provider authentication, network, file, shell, subprocess, side-effect or cost authority.

Promotion evidence: full canonical discovery 459/459 PASS; wrapper benchmark PASS; Android parity fixture generation/build PASS; real Fold 8 reproduced canonical request/result IDs, passed quantum-candidate, low-benefit classical, insufficient-budget fallback, resource-limit fallback, malformed-before-route, unknown-submit pre-provider rejection and cancel-before-dispatch rejection; `V21_SUMMARY=7/7`; cold launch 321 ms; live PID; no FATAL. The fixture was removed and production remained v0.9.3/code46 unchanged.

Quantum routing is advisory classification only. A `quantum_candidate` result never authorizes or submits a QPU job.

Next: begin Game Runtime G0 foundation above the stable language core: define the first engine-agnostic typed Game IR contracts and Engine Bridge boundary for a deterministic one-screen platformer, with no raw engine script/native/shell authority.


## 42. Game Runtime G0 typed Game IR foundation

The first Game Runtime layer is implemented above the stable CHA-X/PL core rather than as new VM opcodes. `chax_game_ir_g0_v0_1.json` defines an engine-agnostic one-screen platformer contract with typed scene/entity/role IDs, integer fixed-unit world/physics values, fixed logical ticks and strict unknown-field rejection.

`chax_pl_game_ir.py` provides deterministic validation, canonical GameID/ReplayID/state hashing and a bounded reference Engine Bridge fixture. The reference bridge proves left/right, jump/gravity, solid collision, enemy death, goal completion and deterministic restart/replay semantics; it is not the production physics/rendering engine.

Promotion evidence: G0-specific tests **14/14 PASS**; full CHA-X/PL discovery **473/473 PASS** (the prior 459 tests plus 14 new G0 tests). Canonical fixture GameID is `b4a7c360dc0ec3c5b439c54e8d98bf5215046dfe38827712fcd890fada8943b9`; death replay ID is `ed2afce6e468340a949af4c65143e5df67edada4bc25c5a61af7788283c847fb`; jump-to-goal replay ID is `770ad2947df06fb7b0d595cb450f1f5b6514de249e283e07d324fcd9bbbd4260`.

No raw engine script, arbitrary file path, native code, network, shell or subprocess authority was added. Production render/frame loop, collision/physics, audio and low-level input remain native-engine responsibilities.

Next: build the first trusted Godot-compatible Engine Bridge package/source generator from validated GameDefinition only. Godot is not currently installed on the development PC, so source-generation/static conformance is the next gate; real-engine execution remains a separate later acceptance gate.


## 43. Game Runtime G0 trusted Godot-compatible Engine Bridge source generator

The first native-engine bridge output is generated from an already validated canonical `GameDefinition`. Game-specific values are emitted only through canonical typed JSON manifests. `project.godot`, `scenes/main.tscn` and `scripts/chax_game_bridge.gd` are fixed trusted templates and remain byte-identical when game content changes.

The static bridge constructs Godot `CharacterBody2D`, `StaticBody2D`, `Area2D`, collision shapes and simple built-in visuals from the typed manifest. It uses fixed trusted resource paths only. Game IR cannot supply GDScript, resource paths, native code, process/network/shell requests or arbitrary file targets.

Static acceptance evidence: focused generator/spec tests **11/11 PASS**; full CHA-X/PL discovery **484/484 PASS**. Canonical G0 ProjectID is `3bfe26a855b5f5f949893645d2bb6b3f13482bb55792a857224d119c63ca8327`. Canonical generated hashes are bridge manifest `0e927d7b00859516e22036420f169d643ec6507ed31033fc7f4253f4e1f1d18d`, game manifest `5f7aa8e739a80202f824e4020d3a1bcd1a81b6b310a3faa0d192591b4cda25c1`, project.godot `a6c9f691bc05f2a17d880ab4e0ea69aa6122038933e99be1be3925c7954e7b4e`, main scene `d07b43c8e0d5508bf16129981a7aa79fbd0fadc29612cc1bc51a9f85bfc29ae6`, and trusted GDScript `7d39399d1ca20cceadf015b472de19053c0b4f10436ad946bd719bd9eadbe200`.

This milestone is **bootstrap_accepted_not_engine_executed**. Godot is not installed on the acceptance PC, so no parser/runtime/headless execution claim is made.

Next: prepare a bounded materialization/headless acceptance harness whose output root is supplied by the developer/test environment rather than Game IR. Real-engine acceptance starts only when an authorized Godot 4 runtime is explicitly available and actually executes the generated canonical project.


## 44. Game Runtime G0 bounded materialization and Godot headless acceptance harness

`chax_pl_godot_acceptance.py` materializes only the exact trusted five-file generated project allowlist beneath a caller-supplied root. Generated absolute/traversal/missing/extra/duplicate paths are rejected and every written byte is re-read for verification. Game IR controls neither the output root nor executable path nor command arguments.

The harness accepts an explicit developer/runtime path, `CHAX_GODOT_BIN`, or PATH discovery for `godot4`/ `godot`. It never downloads or installs an engine. The fixed real-engine command is `godot --headless --path <caller-root> --quit-after 2`; results are `unavailable`, `pass`, or `fail`, with parser/script failures captured as fail.

Acceptance evidence: harness/spec tests **11/11 PASS**; full CHA-X/PL discovery **495/495 PASS**. On the current acceptance PC, runtime discovery returned `UNAVAILABLE`, so real Godot execution remains pending and no native-engine acceptance is claimed.

Next: when an explicitly authorized Godot 4 runtime is available, materialize the canonical G0 project and run this harness for actual parser/runtime acceptance before promoting the native-engine gate.


## 45. Real Godot gate version-observation hardening

The headless acceptance harness now probes the environment-authorized executable with fixed `--version` and requires observed Godot major version 4 before any project dispatch. Godot 3.x or an unparseable/nonzero version probe fails before the generated project can run. The observed version is included in the acceptance result.

Focused harness tests are **13/13 PASS** and full CHA-X/PL discovery is **497/497 PASS**. The canonical G0 project was freshly materialized and all five file hashes matched the previously accepted generator hashes exactly.

The acceptance host still has no discoverable Godot runtime, so the live status remains `unavailable`. No engine installation was performed.

Next: actual Godot 4 headless parser/runtime execution using the already materialized canonical project once a runtime is explicitly available.


## 46. G0 real Godot 4 native-engine acceptance

The G0 Godot gate is now **native_engine_accepted_not_deployed**.

Observed runtime evidence:
- `4.7.2.stable.official.ed1daf0bf`
- valid Windows Authenticode signature by Prehensile Tales B.V.
- runtime SHA-256 `ab1824f85bfd8e0e4128182c000c4003a3e042245b2967848d089b2a04b22424`

The canonical generated project retained accepted GameID/ProjectID/file hashes and was executed by the fixed headless harness. Result: return code 0, empty stderr, no parser/script failure markers, acceptance `pass`.

This acceptance validates the trusted bridge project against a real Godot 4 parser/runtime. It does not grant CHA-X/PL or Game IR any new executable/path/network/shell/native authority.

Next Game Runtime milestone: **G1 scrolling stage**, implemented as typed bounded contracts above the accepted G0 core.


## 47. Game Runtime G1 scrolling-stage typed foundation

G1 is accepted as a typed layer above the accepted G0 Game IR rather than as a mutation of G0.

Canonical G1 typed domains:
- camera target/viewport/look-ahead/clamp margin
- moving-platform motion referencing existing G0 solid entities
- checkpoints with bounded trigger rectangles and respawn points
- hazards
- collectibles
- globally unique stage feature SAFE_TOKEN IDs

The base G0 document is validated by the accepted G0 validator first. G1 StageID pins the resulting base GameID and hashes canonical lexically ordered G1 feature data with domain separation.

Canonical StageID:
`4b343785ad8525d41ed6b1ec6b66954b0e668652c621d6a1fa2351cf98e6d27e`

Canonical base GameID:
`21bbe1dbd9be2be2f50a93714e31b86167fd4157f78429464a5c5f60fd6b6959`

Focused G1 tests are **14/14 PASS**; full CHA-X/PL discovery is **511/511 PASS**.

No raw Godot scripts, arbitrary paths, shell/process/network/native-code authority are introduced. Next G1 gate is trusted Godot-compatible static bridge generation from validated `ScrollingStageDefinition` only.

## 48. Game Runtime G1 trusted Godot-compatible Engine Bridge source generator

The G1 trusted bridge accepts only validated `ScrollingStageDefinition` values and emits a deterministic six-file Godot project. The executable GDScript remains a single static trusted template; all stage-specific camera, moving-platform, checkpoint, hazard, collectible and base-game data cross the boundary only through canonical JSON manifests at fixed `res://` paths.

The generator rechecks canonical StageID and base GameID, derives a domain-separated ProjectID, and rejects tampered identities before generation. Same StageID yields byte-identical files; a stage-only data change changes manifests/ProjectID but not `project.godot`, `main.tscn`, or trusted GDScript.

Static authority checks reject process/network APIs, ResourceLoader, arbitrary loads, `user://`, dynamic eval/exec, shell/subprocess/native authority, and game-derived script text.

Focused G1 bridge tests are **13/13 PASS**; full CHA-X/PL discovery is **524/524 PASS**. Canonical ProjectID is `b449eade280b8614c1ee3f5f58946f26a337ec1900cc5246b28272af68324d96`.

Status: **bootstrap_accepted_not_engine_executed**. Next gate is bounded materialization and real Godot 4 native-engine parser/runtime execution.

## 49. G1 real Godot 4 native-engine acceptance

The G1 generated project now passes the real Godot 4.7.2 parser/runtime gate. A first execution exposed a type-inference Parse Error in moving-platform code that static conformance tests could not detect. The gate therefore rejected source revision v1 even though the process itself returned zero.

The trusted source was corrected with explicit typed locals and promoted as `godot-g1-source-v2`. Canonical ProjectID is now `b449eade280b8614c1ee3f5f58946f26a337ec1900cc5246b28272af68324d96`; trusted GDScript SHA-256 is `6c22dcb51b82e986f5a71aea968330d7ec919209ab5efae1ceb0c300db603b9f`.

The accepted execution used Godot `4.7.2.stable.official.ed1daf0bf`, returned 0, produced empty stderr, and contained no parser/script failure markers. Focused acceptance harness tests are **13/13 PASS** and full CHA-X/PL discovery is **537/537 PASS**.

Status: **native_engine_accepted_not_deployed**. Next language/game-runtime step is the G2 richer-action typed foundation, not additional G1 authority.

## 50. Game Runtime G2 richer-action typed foundation

G2 adds bounded richer-action semantics above the accepted G1 scrolling-stage layer without adding external authority. The typed contract covers player health/invulnerability/knockback/stomp behavior, fixed player animation-state IDs, enemy finite state machines, deterministic event transitions, per-state animation/movement/contact damage/stompability, and declarative SFX/music event cues.

Enemy machines are canonicalized by machine ID; state/event IDs are unique and SAFE_TOKEN-constrained; transitions reference declared states/events and duplicate `(from_state,event)` keys are rejected. All gameplay numeric state remains bounded integer data.

The canonical G1 StageID is pinned into the G2 payload. Canonical ActionID is `86f7b2714d7e0f1cc7f173dd77412764828e49b30e0b834745bb6e899f317b96`.

Focused G2 tests are **16/16 PASS** and full CHA-X/PL discovery is **553/553 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next gate is trusted Godot-compatible G2 static bridge generation; executable GDScript must remain fixed/non-game-derived and all richer-action data must travel only through canonical typed manifests.

## 51. Game Runtime G2 trusted Godot-compatible Engine Bridge source generator

The trusted G2 bridge accepts only validated `RichActionDefinition` values and emits a deterministic seven-file Godot project. It reuses accepted G0/G1 canonical manifests, adds a canonical `action_manifest.json`, and keeps executable GDScript fully static/non-game-derived.

The fixed bridge source supports bounded health/invulnerability/knockback/stomp response, declarative player animation metadata, deterministic enemy FSM event transitions, and declarative audio-event/cue metadata. Animation/audio identifiers remain SAFE_TOKEN-like data and do not cause dynamic resource or audio-file loading.

Same canonical ActionID yields the same ProjectID and byte-identical files. G2-only data changes may change ActionID, ProjectID and action/bridge manifests but cannot alter project.godot, scene, trusted GDScript, or the pinned G0/G1 game/stage manifests.

Focused G2 bridge tests are **13/13 PASS**; full CHA-X/PL discovery is **566/566 PASS**. Canonical ProjectID is `e0629ce0a6a7d7f605d6f55b35b905435265259d33151fa83773bb8fb6faae61`.

Status: **bootstrap_accepted_not_engine_executed**. Next gate is bounded materialization and real Godot 4 native-engine parser/runtime execution.

## 52. G2 real Godot 4 native-engine acceptance

The canonical G2 seven-file project passes the real Godot `4.7.2.stable.official.ed1daf0bf` parser/runtime gate at trusted bridge revision `godot-g2-source-v1`.

The materializer verified canonical ActionID, pinned G1 StageID, ProjectID and every accepted file SHA-256 before execution. The headless run returned 0, stderr was empty, and no SCRIPT ERROR / Parse Error / Parser Error markers were present.

Focused G2 acceptance harness tests are **13/13 PASS** and full CHA-X/PL discovery is **579/579 PASS**.

Status: **native_engine_accepted_not_deployed**. The next language/game-runtime milestone is G3 Game HIR compiler foundation: higher-level typed PLAYER/ENEMY/PLATFORM/HAZARD/STAGE constructs lowered deterministically into accepted typed Game IR while preserving default-deny authority.

## 53. Game Runtime G3 Game HIR compiler foundation

G3 adds a higher-level typed game authoring layer above G2. Bootstrap constructs cover STAGE, PLAYER, PLATFORM, HAZARD, CHECKPOINT, COLLECTIBLE, ENEMY and AUDIO. Reusable verified templates initially include `walker_basic_v1`, `static_v1` and `ping_pong_v1`.

The compiler canonicalizes all HIR lists, rejects unknown fields and unsafe IDs, derives a domain-separated HIR ID, lowers deterministically into a G2 document, and requires the existing G2 validator to accept the result. No raw FSM scripts, engine code, arbitrary paths, IO, network, processes or dynamic imports are available.

Canonical HIR ID is `1251f440e718baaba99a56093aef0fcc46673e1eb2d3cb392f61516ee4e356ce`. The canonical lowered output reproduces the already accepted G2 ActionID `86f7b2714d7e0f1cc7f173dd77412764828e49b30e0b834745bb6e899f317b96` exactly.

Focused G3 tests are **16/16 PASS**; full CHA-X/PL discovery is **595/595 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next milestone is G4 AI level authoring constrained to producing validated G3 HIR only.

## 54. Game Runtime G4 AI level-authoring foundation

G4 adds bounded specialist-assisted level authoring above G3. The request selects only registry-known profiles and bounded goals/seed/difficulty. Trusted code turns that request into fixed-grammar pure-compute specialist problems, verifies each returned result/provenance pair, and emits only G3 HIR.

The canonical path uses OR-Tools for verified motif selection, Z3 for bounded hazard-position constraints, and SymPy for the goal-position formula. Canonical AuthoringID is `a773f6da7f72080760054921e9e1276e2fc2be7e4504c9b99c6bfbc075ffbca1`.

The canonical G4 output reproduces G3 HIR ID `1251f440e718baaba99a56093aef0fcc46673e1eb2d3cb392f61516ee4e356ce` and the native-engine-accepted G2 ActionID `86f7b2714d7e0f1cc7f173dd77412764828e49b30e0b834745bb6e899f317b96` exactly.

Focused G4 tests are **18/18 PASS**; full CHA-X/PL discovery is **613/613 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next milestone is G5 deterministic automated playtest/telemetry/Verifier foundation.

## 55. Game Runtime G5 deterministic automated-playtest foundation

G5 adds canonical PlaytestPlan, generated sequential InputFrames, ordered frame telemetry, deterministic progress/stuck/death/goal metrics, Verifier/Judge evidence and proposal-only repair selection above the accepted G4/G3/G2 stack.

The canonical `right_jump_v1` bot derives jump tick 32 from game geometry, reaches the reference goal at tick 119, scores 100, passes bounded range verification, receives judge result `reject`, and emits no repair proposal. Canonical PlanHash is `c1721bb29b63e9e8935e928572d9d12f7b9cd0f04d8548aba1af7ffbe01bda35`; TelemetryID is `9132dd38d7519b29636fc4cfe302d41c65256a02cfc41ecac1779d98744a035c`; EvidenceID is `bed3b1de873d5effadf1873265627b04ec52c0d6da52471a5cfbe789c9a2102c`.

Failure traces deterministically map only to typed, non-applied repair proposals. Focused G5 tests are **19/19 PASS** and full CHA-X/PL discovery is **632/632 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next milestone is G6 bounded versioned self-improving build-loop orchestration.

## 56. Game Runtime G6 bounded self-improving build-loop foundation

G6 closes the first bounded Author -> Compile -> Playtest -> Verify -> Patch -> Re-run loop. Candidate patches are derived only from G5 typed proposals, modify only an explicit G3 scalar allowlist, compile through existing G3/G2 validation, and are replay-tested before selection.

Each root/candidate is an immutable revision record with parent/diff/HIR/Action/authoring/playtest identities and a canonical HIR snapshot. Only strict quality-score improvement updates best; ties and regressions are rejected, invalid patches stop closed, and rollback returns the exact parent snapshot.

Canonical LoopPlanID is `5acad23078cad83130a169f35a8070a2021a15697d386cc7d804eb5b605f16aa`; canonical RunID is `69fae8adbf75e7542137124cf9cb70f50409b91f9cee4dcbfe63f8f86a0698f8`; canonical best RevisionID is `881c9cf76ae64bbd8dd90022fc2716067a0dbb6d0bb7ddabf91426e5950ed404`.

Focused G6 tests are **19/19 PASS** and full CHA-X/PL discovery is **651/651 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next milestone is G7 polished multi-stage platformer foundation.

## 57. Game Runtime G7 phase 1 polished multi-stage WorldGraph foundation

G7 phase 1 introduces a canonical multi-stage WorldGraph above the accepted G3/G4/G5/G6 stack. A world contains two or more validated G3 stages, typed transitions/unlocks, a bounded save profile, registry-known boss/animation/audio/package/render/input profiles, and deterministic per-stage regression-plan references.

Every embedded stage is compiled through the existing G3 -> G2 validators. Unknown fields, duplicate IDs, dangling stage references, duplicate `(from,event)` transition keys, unreachable stages, unsafe profile IDs and missing regression coverage fail closed.

Canonical WorldID is `c64e55d2a81f2bb13a156de4c266ec8f0dba1c1d48a4b4b48eec2238499867b2`; canonical manifest SHA-256 is `4eed4a5a700eb8e4029c8e17d85bec0f81b77287b1886171026b07b24e10515f`.

Focused G7 phase-1 tests are **21/21 PASS** and full CHA-X/PL discovery is **672/672 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next G7 phase is typed persistent WorldSaveState/transition reduction plus deterministic cross-stage regression execution.

## 58. Game Runtime G7 phase 2 WorldSaveState / transition / cross-stage regression

G7 phase 2 adds immutable canonical WorldSaveState snapshots pinned to G7 WorldID, deterministic declared-edge transition reduction, bounded checkpoint/score persistence, and deterministic world-wide regression execution.

The accepted two-stage fixture yields initial SaveStateID `8b676eb55a0006cabebb01deeaf93bc976e8f15da81261f41a7c53864b257a8d`, transition ResultID `62c4bf66a333a23dbb6d22981ceae01dc6eb27e2190de074130faf5b6538fd3d`, and WorldRegressionID `03f73ec75ba3e58dc407cd666df5c1b5baa8365b374205054eeff907d4c21889`.

Both canonical stages run through the accepted G5 reference-playtest path and score 100; the world status is PASS. A deliberately failing stage makes the whole world gate FAIL. Focused phase-2 tests are **22/22 PASS** and full CHA-X/PL discovery is **694/694 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next G7 phase is a trusted static multi-stage Godot World Bridge generator.

## 59. Game Runtime G7 phase 3 trusted static Godot World Bridge

G7 phase 3 emits a deterministic fixed-path Godot world project from accepted G7 phase-1/2 typed contracts. The accepted G2 bridge source is included byte-identically and a small static G7 subclass performs typed stage-bundle selection, declared world transitions and in-memory checkpoint/score state.

Canonical WorldProjectID is `9c43834c0a7f121d373d86d55eec8d95dd6ef6e60060d14aa6e2558dc596c96f`. Same input yields byte-identical eight-file output; semantic world changes cannot alter project/scene/trusted scripts.

Focused phase-3 tests are **22/22 PASS** and full CHA-X/PL discovery is **716/716 PASS**.

Status: **bootstrap_accepted_not_engine_executed**. Next gate is bounded materialization and real Godot 4 parser/runtime execution.

## 60. Game Runtime G7 phase 4 real Godot multi-stage world acceptance

The canonical eight-file G7 WorldProject now passes a real Godot `4.7.2.stable.official.ed1daf0bf` headless parser/runtime gate. WorldID, WorldProjectID, initial SaveStateID and every materialized file hash are verified before dispatch.

The fixed headless command returned 0, stderr was empty and no parser/script failure marker appeared. Focused phase-4 tests are **14/14 PASS** and full CHA-X/PL discovery is **730/730 PASS**.

Status: **native_engine_accepted_not_deployed**.

This gate proves real-engine load, not yet an actual native stage transition/save restore. The next phase is a fixed acceptance-only native transition/save smoke test.

## 61. Game Runtime G7 phase 5 native stage-transition/save smoke

G7 phase 5 proves the accepted canonical WorldProject can execute a real declared world transition in Godot 4 while preserving typed in-memory stage progress.

A static acceptance-only overlay starts at `g1_stage_01`, records `checkpoint_01` and score `321`, invokes only declared `goal_reached`, transitions to `g1_stage_02`, unlocks exactly stages 1/2, and preserves the exact stage-1 checkpoint/score.

Real Godot `4.7.2.stable.official.ed1daf0bf` returned 0 with empty stderr and no parser/script markers. EvidenceID is `f26266d8c0d94a1293b8d1d163ded742f2c15f16bf0ddd1f4be4b68f0d5367d5`.

Focused phase-5 tests are **15/15 PASS**; full CHA-X/PL discovery is **745/745 PASS**.

Status: **native_transition_save_smoke_accepted_not_deployed**. Next G7 phase is typed boss encounter / `boss_defeated` transition support above accepted G2 state-machine semantics.

## 62. Game Runtime G7 phase 6 typed boss encounter / boss_defeated transition

G7 phase 6 composes boss semantics from accepted G2 combat/state-machine data rather than adding a new combat runtime. The canonical `boss_guardian_v1` has health 3 and takes accepted G2 stomp damage 1. Hits 1 and 2 retain a nonterminal boss state and emit no world event. Hit 3 verifies the accepted `stomped -> defeated` G2 state transition and only then emits typed `boss_defeated`.

Canonical BossEncounterID is `f0372fdb42b8455bacbaa95900f1f3f8cf1a0db9fd0e5585f9eee1d2602d1675`; preterminal EvidenceID is `360d1384e7060a10f762d75d7cdd925c4a7d8da0904828f1a7510713add7f59e`; defeat EvidenceID is `bc0bb03a23a4d743398256aa9b50e7ca33192453c94c1c6e112f66592874802d`; declared world transition ResultID is `b86291242d47e3a7da0df2d35924ab822646631fcdba893c3fa2734c8332666c`.

Focused phase-6 tests are **21/21 PASS** and full CHA-X/PL discovery is **766/766 PASS**.

Status: **bootstrap_accepted_not_deployed**. Next phase is an isolated real-Godot boss smoke proving preterminal no-transition and terminal Stage-2 -> Stage-3 progression.

## 63. Game Runtime G7 phase 7 real Godot boss smoke

G7 phase 7 proves the phase-6 boss contract in real Godot 4. The canonical three-stage boss WorldProject is materialized with all eight base hashes pinned, then one fixed acceptance-only script drives the already accepted G2/G7 runtime.

In the accepted run, hits 1 and 2 reduce fixed boss health to 2 and 1 while remaining on `g1_stage_02`. Hit 3 reaches health 0, applies accepted G2 `stomped`, verifies terminal state `defeated`, and only then invokes typed `boss_defeated`, which follows the declared WorldGraph edge into `g1_stage_03`.

Godot `4.7.2.stable.official.ed1daf0bf` returned 0 with empty stderr and no parser/script markers. Native boss EvidenceID is `450f054191c2bf68232f7a0333bdefc935fab5b2c51120fad31579af6a116f4d`.

Focused phase-7 tests are **16/16 PASS** and full CHA-X/PL discovery is **782/782 PASS**.

Status: **native_boss_smoke_accepted_not_deployed**. Next phase is bounded persistent save/load using registry-known slot IDs and fixed trusted paths.

## 64. Game Runtime G7 phase 8 allowlisted persistent save/load

G7 phase 8 adds persistent WorldSaveState storage through registry-known save slots only. `save_basic_v1` permits `slot_1`, `slot_2`, and `slot_3`; trusted code maps those IDs to three fixed `user://` files. No world/model/caller path input exists.

The canonical Stage-2 fixture has SaveStateID `7e0d42b52e1f83c960167cb0d895aecd6e492ae404938200da72cae773be3bd0` and slot-1 PayloadID `5d65cbdd8c74b514c161b8c8ff313bf9cda1166511622f2fcdda04c616917da6`.

Real Godot 4.7.2 saves that state, advances to Stage 3, reloads slot 1, and restores Stage 2 / unlocks 1+2 / `checkpoint_01` / score 654 exactly. Godot and Python canonical IDs match. Native EvidenceID is `0cad499c12fefc97f9a19d65deb6584ecf4aaafc002c9954bfd89f41f17ca162`.

Focused phase-8 tests are **36/36 PASS** and full CHA-X/PL discovery is **818/818 PASS**.

Status: **native_persistence_accepted_not_deployed**. Next phase is bounded native performance profiling, followed by Android packaging.

## 65. Game Runtime G7 phase 9 native performance profiling

G7 phase 9 profiles one fixed read-only runtime workload in real Godot: 20 samples x 200 iterations x 4 lookups = 16,000 accepted lookups. Canonical ProfileShapeID is `70dfe22c399cdc3da5af918eb6708be5e933bbba50316e08e6c37a6a2d2a41aa`.

Timing does not enter the shape or any gameplay identity. Two accepted Godot 4.7.2 runs preserved the same shape and structural counts while producing different timing observations: run 1 total/median/p95 = 23,227/1,162/1,181 us; run 2 = 23,225/1,149/1,195 us.

Focused phase-9 tests are **17/17 PASS** and full CHA-X/PL discovery is **835/835 PASS**.

Status: **native_profile_accepted_not_deployed**. Next phase is isolated Android packaging/export, followed by device-runtime acceptance.

## 66. Game Runtime G7 phase 10 isolated Android packaging/export

G7 phase 10 exports the accepted canonical WorldProject to an isolated arm64 Android debug package `com.kenta.chax.g7game` without modifying or installing over Fold LocalAI production. PackageShapeID is `16df525228c83f2bf1b6006badd696348ef797427729fdb839b17b444d1b95ae`.

Two real Godot 4.7.2 exports produced different whole APK hashes but identical verified structure: package/version/SDK metadata, zero permissions, arm64-only native libraries, 113 archive entries, entry-set SHA-256 `35290677743491b7e4b43e183457d04e3e7289434ca452220da64734b845f90c`, signer certificate, and v2/v3 signatures.

Focused phase-10 tests are **18/18 PASS** and full CHA-X/PL discovery is **853/853 PASS**.

Status: **android_package_accepted_not_installed**. Next phase is isolated Galaxy Z Fold 8 install/launch/runtime acceptance with production-integrity proof.

## 67. Game Runtime G7 phase 11 Fold 8 native runtime acceptance

G7 phase 11 installed the accepted isolated package `com.kenta.chax.g7game` on the real Galaxy Z Fold 8 / SCG41, verified the installed base.apk SHA against the phase-10 artifact, and observed successful Godot 4.7.2 native initialization, GL compatibility renderer setup, SurfaceView creation, focused G7 task and a live foreground process without fatal/native/script/parser failure.

Production `com.kenta.foldlocalai.native` remained exactly versionCode 49 / versionName 0.9.6 with unchanged first-install time, last-update time and base.apk path before, after, and after cleanup. The isolated fixture was then uninstalled successfully.

DeviceAcceptanceShapeID is `033b965f22bb792f4afd11f4c16039c0d1720738a60c7ca738892a5ba44a6267`; stable EvidenceID is `0230d71aa650e1ec519db5bd416f5f27cfba3b1ca2b31fc63ae71cd76285f18d`. PID is deliberately observation-only.

Focused phase-11 tests are **12/12 PASS** and full CHA-X/PL discovery is **865/865 PASS**.

Status: **fold8_runtime_accepted_cleaned_not_deployed**. Next phase is a fixed on-device gameplay-state smoke proving deterministic world progression on the Fold 8.

## 68. Game Runtime G7 phase 12 Fold 8 gameplay-state smoke

G7 phase 12 runs a fixed zero-permission acceptance package `com.kenta.chax.g7game.probe` on the real Galaxy Z Fold 8 and drives the accepted world runtime through Stage 1 -> Stage 2 -> boss defeat -> Stage 3.

The device reproduces canonical Stage-2 SaveStateID `7e0d42b52e1f83c960167cb0d895aecd6e492ae404938200da72cae773be3bd0` after recording `checkpoint_01` / score 654 and final SaveStateID `d8ddbb6f9a8cd5bd90731f5e7d0d495df2d94c8e8e5246e9c1705b8662cf3f12` after declared `boss_defeated`, while retaining the Stage-2 checkpoint/score.

ProbeShapeID is `060daa6ee99d15f1fdbd9ddfc2f500f08b1d5c9653b70696a69b132031479e4c`; APK SHA-256 is `0b6cbd9a978d433546d302ad61915993e0ff3658df3d4ddf1594c5c28d65a8ea`; stable device EvidenceID is `5dc50efb1faa11d572b6fbacd577b082f66df85258d4b36eb825640d29ca7caf`.

Production Fold LocalAI remained unchanged before/after/cleanup and the isolated probe was removed successfully.

Focused phase-12 tests are **16/16 PASS** and full CHA-X/PL discovery is **881/881 PASS**.

Status: **fold8_gameplay_accepted_cleaned_not_deployed**. Next phase is on-device persistent save/load through the accepted fixed slot registry.

## 69. Game Runtime G7 phase 13 Fold 8 persistent save/load

G7 phase 13 reuses the exact accepted phase-8 fixed-slot persistence adapter on the real Fold 8. The isolated zero-permission package saves canonical Stage-2 state to `slot_1`, mutates to Stage 3, reloads the real file, and restores Stage 2 / unlocks 1+2 / `checkpoint_01` / score 654 with the canonical SaveStateID and PayloadID.

ProbeShapeID is `91d175f2f33066044c6cdb7a258ed5ca84d9ebb59588aa0a6a2319841eca498a`; final APK SHA-256 is `2a728fbe70ab24dc2038f0a70ba7cc43498c9b2c92300db6713b269131dd0bd7`; device EvidenceID is `1005bbf4488aa67cff5f45f98ede9bef8b931272b9dc8a2bd2d92dccab32c897`.

Android launcher recreation initially produced duplicate identical evidence and was correctly rejected. The accepted design reuses the canonical persisted slot as a one-run guard, so the real final run produced exactly one evidence record while the slot remained directly inspectable in the app sandbox. The fixed slot was then cleaned and the fixture uninstalled; production remained unchanged.

Focused phase-13 tests are **16/16 PASS** and full CHA-X/PL discovery is **897/897 PASS**.

Status: **fold8_persistence_accepted_cleaned_not_deployed**. Next phase is fresh-process / cold-restart persistence restoration.

## 70. Game Runtime G7 phase 14 Fold 8 visual gameplay gate

G7 phase 14 proves that the accepted runtime is visibly rendered and directly operable on the real Galaxy Z Fold 8. The isolated zero-permission package `com.kenta.chax.g7game.visual` adds a trusted HUD/touch overlay and a magenta acceptance marker attached directly to the real player Node2D.

Real Fold screenshot evidence proves the visible game surface: 1952x1236 screenshot SHA `f2ff548e71882ce3dbaaf218288456182de584036825c96004c59595a68e9cbf`, 1,830 detected player pixels, 60,236 platform pixels, and a 1,240-pixel marker around the real player. Runtime touch evidence independently moved the actual player from x=40.0 to x=136.0 (delta +96.0). Screen-space movement is not required because the accepted gameplay camera may follow the player.

VisualShapeID is `9a304818c78e4da337966c0770cc61b072f94e376433b8c8931a665b6c33c79e`; APK SHA-256 is `2f257ac109fa8fcade3d2f626e1fb956745ecdb81270ea5a89f4f7bd41d75a7b`; Device Visual EvidenceID is `bdcdb6d2b1e7a89bced5692b08b1c567f53ff2b11420043bbde2cbfb410c4ba6`.

Production remained unchanged at versionCode 54 / versionName 0.9.11 and the isolated visual fixture was removed after evidence capture.

Focused phase-14 tests are **14/14 PASS** and full CHA-X/PL discovery is **947/947 PASS**.

Status: **fold8_visual_gameplay_accepted_cleaned_not_deployed**. Next phase is an original rich visual foundation with layered parallax, terrain presentation, animation and VFX while preserving the accepted game semantics.
## 71. Game Runtime G7 phase 15 original rich visual foundation

G7 phase 15 adds a typed original presentation profile above the accepted gameplay runtime. `moonlit_canopy_v1` defines four parallax depth layers, moss/stone terrain presentation, original `forest_runner_v1` player presentation, original `thorn_guard_v1` enemy presentation, bounded moon/fog/mote VFX and polished touch/HUD skins.

VisualProfileID is `5db6b3bf3e4aaa1b8e96daf9a79c4a45a6d6ead894e241ea5e140e7aa8ea0a2a`; RichShapeID is `76e246c6c76417fff8a8ecfa9c789efe325184c4214c7d7b8bc3e25a44af06af`.

Real Fold 8 acceptance uses isolated zero-permission `com.kenta.chax.g7game.rich`: 180 rendered frames average 119.9 fps with p95 8.3 ms, right-touch moves the real player +1344.0 runtime units, the 1952x1236 rich screenshot SHA is `8b8b2641558d8d3d54f7d36ea73a1417bd625300e9073c70b85856e0dc23d664`, and device EvidenceID is `c2641e4a9c05ed1bc22c0a3ad7cb894f5ab37d41510b768fa6be4df4229ead28`.

Focused phase-15 tests are **36/36 PASS** and full CHA-X/PL discovery is **947/947 PASS**.

Status: **fold8_rich_visual_accepted_fixture_installed**. Next phase deepens stage-specific visual continuity, animation, camera and bounded VFX polish while keeping gameplay semantics unchanged.

## 72. Game Runtime G7 phase 16 rich visual continuity

G7 phase 16 adds typed stage-specific presentation continuity above the accepted `moonlit_canopy_v1` rich foundation without changing gameplay authority.

Stage variants are `moonlit_canopy_stage_v1`, `thorn_ruins_stage_v1` and `moonfall_summit_stage_v1`. Each uses registry-known palette/motif, bounded camera look-ahead/smoothing, bounded soft-luma transition timing, bounded fog/motes/sparks and runtime-state-derived player/enemy animation polish.

ContinuityProfileID is `609467518bda1164a20776c4befcff8f8c7764d6be9aebc347deda65f0837ce2`; ContinuityShapeID is `a8989474492205bdc2d5758951fcbdfc76cc745ec02a607b6d4c44126884d0ee`.

Real Godot 4.7.2 revalidation reproduces Stage 1 -> Stage 2 -> Stage 3 continuity with PC smoke EvidenceID `6fbc324420cec79070e4493f9a99fd9313ec9568d1e17dff487c516c7a168d83`. Accepted Fold-8 evidence keeps 180-frame performance at 119.7 fps average / 8.3 ms p95; Stage-3 screenshot SHA is `4d1829cf1248c42b38a34a0f6ca1e8a4c4de0081785f49a08f30869ffe30a6e3`; Device EvidenceID is `9f987664a72f335bbe586dce41cf862e25d4a223a498a074e5ccae15ecfdd1ed`.

Focused phase-16 tests are **42/42 PASS** and latest full CHA-X/PL discovery is **995/995 PASS**.

Status: **fold8_visual_continuity_accepted_cleaned_not_deployed**. Next presentation phase is original sprite/animation-atlas plus bounded lighting/post-FX/foreground-depth polish. Fresh-process persistence remains required before deployment.

## 73. Game Runtime G7 phase 17 original sprite/animation-atlas + bounded lighting/post-FX/depth

G7 phase 17 adds two closed original atlases above the accepted phase-16 continuity runtime: `forest_runner_atlas_v1` (8 player frames) and `thorn_guard_atlas_v1` (6 enemy frames), with runtime-state-derived animation only. It also caps stage foreground depth at 8 nodes, point lights at 2 and post-FX at 7 nodes.

Canonical SpriteFxProfileID is `46b511f3626ec4a2d837932f035829492fd5d89d562dd04d7e720389a272fd6f`; SpriteFxShapeID is `40ede1d0145773d0cdf2df1e52c02ae98c55c63d9a9551d03c85a0abcabe9381`.

Real Godot 4.7.2 revalidation produced 133.1 fps average / 6.9 ms p95. Accepted Fold-8 evidence produced 109.3 fps average / 8.3 ms p95, APK SHA `393d0a468640c2a9c92bbc83cb5570fb98e1c8b555b86ac067610b9b257f2888`, screenshot SHA `c75a8f5e528c0d18d13d7b29e4673db96c9c27e99506e67cf7766695cc0c06b4`, and Device EvidenceID `ebd1a955ced5463064a8356d069a819c2031811b629fb7542cdbe819dd002b54`.

Focused phase-17 tests are **53/53 PASS**; latest full CHA-X/PL discovery is **1048/1048 PASS**.

Status: **fold8_sprite_fx_accepted_cleaned_not_deployed**. Next phase is original stage-specific environment/character art-pack and boss presentation polish with the same bounded authority/performance constraints.
