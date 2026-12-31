# CHA-X Evolution Roadmap

Updated: 2026-09-15 JST
Status: CANONICAL EVOLUTION / FUTURE ARCHITECTURE

## Purpose

This document preserves the full CHA-X evolution path from the original proposal through the current implementation and the accepted expansion direction.

Use it so that a new ChatGPT/Codex chat can answer all of these without reconstructing history from old conversations:

- Why CHA-X was created
- What the original design intended
- What has already been implemented and measured
- What changed after real-device / real-PC testing
- What CHA-X should become inside Fold LocalAI OS
- What must remain deliberately small, deterministic and safe
- How CHA-X should coexist with MCP / A2A instead of competing with them

This is not the live implementation-state file. For the exact installed version and next coding action, read `docs/FOLD_LOCALAI_CURRENT_STATE.md` first.

Related canonical documents:

1. `FOLD_LOCALAI_PROJECT_HUB.md`
2. `docs/FOLD_LOCALAI_CURRENT_STATE.md`
3. `docs/FOLD_LOCALAI_DECISIONS.md`
4. `fold-localai/docs/CHA_X_DESIGN.md` — original/current protocol design baseline
5. `fold-localai/docs/CHA_X_SEMANTIC_ADAPTER.md` — human-language boundary design
6. `fold-localai/docs/CHA_X_EVOLUTION_ROADMAP.md` — this file; history + accepted future direction
7. `docs/FOLD_LOCALAI_MAX_POWER.md` — wider Fold LocalAI OS architecture

---

# 1. Original idea

CHA-X means:

**Compact Hidden Agent eXchange**

The original problem was that agent/tool communication was wasting time and tokens by repeatedly generating and parsing natural-language prose for machine-to-machine work.

Original principle:

`Human Japanese -> Planner/Reasoner -> compact CHA-X -> Validator -> allowlisted executor -> compact result/delta -> human language only when needed`

CHA-X was explicitly **not** intended as a secret language.

It was designed as:

- compact semantic IR
- deterministic wire representation
- state-delta protocol
- allowlisted Action-ID interface
- validator boundary before side effects

The original safety rule was already strong:

> The LLM never emits arbitrary shell / ADB / SSH text for execution when a typed Action ID can represent the operation.

## Original CHA-X/1 shape

Example:

`v1;i1;t1;aZ`

Original fields:

- `v` = protocol version
- `i` = intent
- `t` = target
- `a` = action / typed argument payload
- `r` = result
- `c` = confidence
- `n` = next action
- `d` = state delta

Original intent namespace:

- `0` NONE
- `1` CHECK
- `2` OPEN
- `3` CLOSE
- `4` READ
- `5` WRITE
- `6` EXEC
- `7` TAP
- `8` BACK
- `9` QUERY
- `A` FIX

Original result namespace:

- `0` OK
- `1` FAIL
- `2` RETRY
- `3` UNKNOWN
- `4` BLOCKED

Original target namespace:

- `0` SYSTEM
- `1` ADB
- `2` APP
- `3` UI
- `4` FILE
- `5` SSH
- `6` PC
- `7` NETWORK
- `8` TASKER

Original core rules:

1. No natural-language prose in CHA-X mode.
2. No Markdown in machine traffic.
3. Unknown values are not guessed.
4. Only changed state is resent.
5. Action IDs are allowlisted.
6. Typed arguments are validated.
7. Validator runs before executor dispatch.
8. Raw shell / ADB / SSH command strings are not accepted as executable payloads.
9. NORMAL mode remains separate from CHA-X mode.
10. Benchmark wins must be measured, not assumed.

---

# 2. Original implementation plan

The first planned implementation introduced:

- `ChaXMode`
- `ChaXFrame`
- `ChaXCodec`
- `ChaXValidator`
- `ChaXActionRegistry`
- `ChaXExecutor`
- `ChaXSessionState`
- `ChaXMetrics`

Initial benchmark actions were intentionally narrow:

- `14` ADB_STATUS
- `15` FOREGROUND_APP_READ
- `01` OPEN_REGISTERED_APP
- `16` DEVICE_BASIC_STATE_READ

The first release deliberately avoided unrestricted real ADB/SSH mutation.

The design philosophy was:

**prove parser + validator + metrics + safe execution first; expand authority only after evidence.**

---

# 3. Evolution from CHA-X/1 to CHA-X/2

Real testing validated the main hypothesis: removing unnecessary natural-language generation from machine paths can produce a very large latency reduction.

Observed milestone for the semantic task `Fold 8のADB接続状態を確認して`:

- old normal local answer: TTFT about 31.9 s / total about 43.2 s / 441 B
- CHA-X/1 Qwen compiler: TTFT about 0.883 s / total about 1.733 s / 18 B
- direct CHA-X input: zero model generation
- deterministic local Japanese compiler: about 1.7–3.4 ms on-device / `GEN 0`

CHA-X/2 then added real state-delta behavior and a real transport path:

`Fold -> CHA-X/2 -> Tailscale -> PC CHA-X server -> allowlisted ADB -> CHA-X result -> Fold`

PC-side ADB state was further optimized with event-driven `adb track-devices` caching.

Observed warm PC-local ADB-state reads were approximately:

- 4.885 ms
- 1.181 ms
- 1.036 ms
- 0.997 ms
- 0.982 ms

This established an important design fact:

> CHA-X is useful not only because its strings are short, but because it lets the system bypass expensive language generation and use deterministic machine paths.

---

# 4. Semantic Adapter milestone

The next architectural improvement was to formalize the human-language boundary.

Accepted boundary:

`Human text / voice -> Local Semantic Adapter -> CHA-X -> Validator -> Executor/Agent -> CHA-X -> Local Renderer -> human-facing text only when needed`

High-confidence user requests may compile deterministically without LLM generation.

Examples:

- Fold 8 ADB status -> `v2;i1;t1;aZ`
- foreground app read -> `v2;i4;t3`
- battery/basic state read -> `v2;i4;t0`
- registered app 01 open -> `v2;i2;t2;a01`

Known results may render deterministically:

- `pc:1` -> `PC接続中`
- `adb:1` -> `ADB接続中`
- `adb:0` -> `ADB未接続`
- `bat:77` -> `バッテリー77%`
- `fg:FL` -> `前面アプリ: Fold LocalAI`

Real Fold 8 acceptance observations included:

- ADB status: `GEN 0`, about 35.9 ms, VALID 1
- battery state: `GEN 0`, about 137.1 ms, VALID 1

The key architectural rule became:

> Natural language exists at the human boundary. Internal machine traffic remains CHA-X and is not expanded back to Japanese merely for transport.

---

# 5. Current correct role of CHA-X

CHA-X should **not** try to replace every external AI protocol.

Its strongest role is inside Fold LocalAI OS as a compact internal semantic/execution IR.

Conceptual position:

```text
Human / Voice
     |
Semantic Adapter
     |
Reasoner / Planner
     |
========= CHA-X =========
 |       |       |       |
Memory   Z3    Python    ADB
 |       |       |       |
Graph OR-Tools Quantum Tasker/PC
==========================
     |
Validator / Capability boundary
```

External standardized protocols may sit outside this boundary:

```text
External Agent -- A2A --> Fold LocalAI OS
External Tool  <-- MCP --> Fold LocalAI OS
                          |
                       CHA-X IR
                          |
                    internal engines
```

Rule:

**Outside: use standards when useful. Inside: keep CHA-X compact and controlled.**

---

# 6. Critical lesson: do not make CHA-X a bloated language

CHA-X should not become a general-purpose programming language.

Its job is to describe:

- intent
- target/capability
- typed action
- typed arguments
- execution/result state
- compact deltas
- routing/correlation metadata

Complex reasoning stays in the Reasoner / Planner.

Complex optimization stays in Z3 / OR-Tools / Python / Lean / Quantum tools.

CHA-X should remain intentionally boring, deterministic and easy to validate.

This is a core design principle:

> Make the intelligence above CHA-X smarter. Keep CHA-X itself small.

---

# 7. Specification-first next step

Before a major protocol expansion, create a single machine-readable source of truth.

Desired structure:

```text
CHA-X SPEC / SCHEMA
        |
        +--> Kotlin codec / validator
        +--> Python codec / validator
        +--> C++ / Rust later if useful
        +--> conformance tests
        +--> test vectors
```

Why this is required:

The current Kotlin and Python implementations intentionally expose different subsets in some places. For example, Android has registry knowledge that the current real PC executor does not expose because the PC path is still read-only / tightly allowlisted.

That is safe today, but manual duplication will become protocol drift as CHA-X grows.

Therefore the next protocol architecture work should prioritize:

1. formal field definitions
2. action registry schema
3. argument types
4. result/error registry
5. canonical encoding order
6. compatibility/version rules
7. conformance test vectors
8. generated or schema-validated implementations

---

# 8. Revised CHA-X/3 direction

The original `CHA_X_DESIGN.md` mentioned an early possible CHA-X/3 direction based on embedding/vector-assisted routing.

That idea is **not deleted**, but it is no longer the preferred definition of protocol version 3.

Vector/embedding routing belongs above or beside the protocol as a routing technique. It should not define the core wire-version milestone.

The revised preferred CHA-X/3 protocol work is:

## Required additions

- request/correlation ID
- namespace or capability domain
- explicit typed Action ID
- typed arguments
- structured error/result code
- flags
- synchronization epoch
- sequence number

Conceptual model:

```text
version
request_id
namespace
address/target
action_id
typed_args
flags

result
confidence
error

epoch
sequence
delta
```

Important: the semantic model can be readable while the wire representation stays very short.

Example semantic meaning:

```text
namespace = DEVICE
action = READ_BATTERY
target = FOLD
```

Possible compact wire representation:

`v3;q7A;n1;a16;t0`

Exact encoding is not accepted yet; it must be benchmarked and specified before implementation.

---

# 9. Separate Semantic IR from Wire Encoding

Future CHA-X should distinguish two layers:

## CHA-X Semantic IR

Stable typed meaning used by planners, validators and adapters.

## CHA-X Wire

Compact transport representation optimized for the specific link.

Concept:

```text
Human / Planner
      |
CHA-X Semantic IR
      |
  +---+----------------+
  |                    |
ASCII compact wire   Binary wire later if justified
```

Do not force an LLM to generate opaque binary.

An LLM-facing compact textual IR may remain the best representation even if machine-to-machine transport later becomes binary.

Binary encoding is an optimization, not the identity of CHA-X.

---

# 10. State synchronization evolution

CHA-X/2 delta-only state is a major performance feature and should remain.

However, distributed / restarted nodes need deterministic recovery.

Future state protocol should support:

- `epoch`
- `sequence`
- delta
- explicit snapshot request
- full snapshot response

Normal path:

`small delta only`

Recovery path:

`sequence gap or epoch mismatch -> request snapshot -> resume deltas`

Example concept:

`e3;s41;d=bat:95`

Exact syntax remains to be specified.

---

# 11. Parallel / DAG execution

Fold LocalAI MAX POWER will need parallel specialist calls such as:

```text
Planner
 |- Memory
 |- Z3
 |- Python
 |- OR-Tools
 |- Web
 |- Quantum
```

CHA-X should eventually support enough correlation metadata to represent this safely.

Candidate semantic fields:

- request ID
- parent request ID
- deadline
- priority
- cancellation

Example execution tree:

```text
Q01 root task
 |- Q02 Memory
 |- Q03 Z3
 |- Q04 Python
 `- Q05 Quantum
```

CHA-X should carry correlation and result metadata; it should not itself become the scheduler or planner.

---

# 12. Capability-based security

The current allowlist model is correct and must remain the foundation.

Future expansion should make authority explicit per agent / adapter / node.

Example:

```text
Agent A capabilities:
- DEVICE_READ
- MEMORY_READ

Not granted:
- FILE_DELETE
- RAW_SHELL
- PACKAGE_UNINSTALL
```

Potential future controls:

- capability IDs
- scoped capability tokens
- nonce / replay protection where required
- message authentication where required
- confirmation policy for high-impact actions

Critical rule:

> Intelligence and authority are separate. A smarter model does not automatically receive broader execution rights.

---

# 13. Verifier-native CHA-X

MAX POWER specialist engines should return compact typed results through the same internal semantic boundary where practical.

Candidates:

- Z3
- SymPy
- OR-Tools
- Python executor
- Lean/verifier
- Quantum Router
- Memory retrieval

Concept:

```text
Planner -> CHA-X request -> specialist
Planner <- CHA-X result  <- specialist
```

The planner should not need one bespoke prose format per specialist.

CHA-X can normalize common result metadata while preserving tool-specific evidence references when needed.

---

# 14. MCP / A2A relationship

CHA-X should not compete with MCP or A2A.

Recommended layering:

- **CHA-X**: private/internal compact IR + execution boundary inside Fold LocalAI OS
- **MCP**: external/general tool interoperability where useful
- **A2A**: external/general agent interoperability where useful

Gateways may translate:

`MCP <-> CHA-X`

or

`A2A <-> CHA-X`

but internal agents should not be forced to inflate every local operation into a heavyweight external protocol if a compact local CHA-X path is sufficient.

---

# 15. Binary / shared-memory future

Do not implement binary CHA-X merely because it sounds faster.

Only consider it after real profiling shows the ASCII/text wire is a meaningful bottleneck.

Possible later optimizations:

- compact binary encoding
- zero-copy local transport
- shared memory between local workers
- event bus
- GPU worker communication
- distributed node routing

Benchmark rule:

**ASCII CHA-X vs candidate optimization must be measured under equivalent workloads.**

If complexity grows much faster than measurable latency/throughput benefit, keep ASCII.

---

# 16. Recommended evolution order

## Phase A — stabilize current CHA-X/2

- finish human-facing read-only semantic router
- preserve raw CHA-X mode
- keep real executor allowlisted
- improve presentation-state snapshot handling
- keep diagnostics and benchmark data

## Phase B — formal specification

- CHA-X normative spec
- machine-readable schema / registry
- canonical test vectors
- conformance tests
- explicit compatibility policy

## Phase C — implementation unification

- Kotlin/Python schema validation or generated registries
- eliminate accidental protocol drift
- centralize Action IDs / target IDs / typed argument definitions

## Phase D — CHA-X/3 core

- request/correlation ID
- namespace/capability domain
- typed action + args
- error/result registry
- epoch + sequence
- snapshot recovery

## Phase E — parallel execution metadata

- parent IDs
- cancellation
- deadline/priority if benchmarks justify them
- DAG result correlation

## Phase F — capability security

- per-agent/per-node capabilities
- explicit side-effect classes
- confirmation policy
- anti-replay/authentication if threat model requires it

## Phase G — MAX POWER specialist integration

- Memory
- Z3
- SymPy
- OR-Tools
- Python
- Verifier/Judge
- Quantum Router

All speak through typed internal contracts rather than ad-hoc prose.

## Phase H — MCP/A2A gateways

Use standards at external boundaries where interoperability is valuable.

## Phase I — optional CHA-X/4 transport optimization

Only after profiling:

- binary wire
- shared memory
- zero-copy/event bus
- distributed routing

---

# 17. Non-goals

Do not evolve CHA-X into:

- a replacement for natural language at the user interface
- a general-purpose programming language
- a freeform shell-command carrier
- a hidden obfuscation scheme
- a replacement for all external standards
- an excuse to bypass validation
- an LLM-only protocol that deterministic code cannot parse

---

# 18. Success metrics

Every major CHA-X revision must be benchmarked against the current best path.

Measure at least:

- TTFT
- total latency
- executor latency
- generated tokens/pieces
- input tokens where applicable
- output bytes
- parse/validation success rate
- malformed-frame rate
- semantic task success rate
- recovery behavior after state desynchronization
- CPU / memory overhead where practical
- security boundary regressions

A new protocol version is not accepted merely because it is more sophisticated.

It must preserve or improve:

- speed
- determinism
- safety
- observability
- interoperability inside Fold LocalAI OS

---

# 19. Long-term target

The long-term target is:

```text
             Fold LocalAI Brain
                    |
                 CHA-X IR
        +-----------+-----------+
        |           |           |
      Memory     Reasoner    Verifier
        |           |           |
      Graph        LLM       Z3/Lean
        |           |           |
        +------- CHA-X ----------+
                    |
        +-----------+-----------+
       ADB         PC        Quantum
     Tasker      Docker      OR-Tools
```

CHA-X becomes the **internal instruction / exchange layer** of Fold LocalAI OS.

The strongest form is not a more verbose CHA-X.

It is a small CHA-X that lets increasingly capable planners, memories, verifiers and executors cooperate with minimal latency and strict authority boundaries.

---

# 20. 2026-09-15 specification-first checkpoint

The first CHA-X/3 specification artifacts now exist as **draft, not deployed protocol**:

- `fold-localai/docs/CHA_X_V3_SPEC_DRAFT.md`
- `fold-localai/spec/chax_v3_registry.json`
- `fold-localai/spec/chax_v3_test_vectors.json`

The registry keeps Actions `01/14/15/16` typed and allowlisted, adds explicit namespaces/capabilities, result/error registry, epoch/sequence recovery semantics, and preserves default-deny authority. The initial conformance vectors cover valid read requests/results, snapshot recovery, blocked unknown actions, and malformed typed arguments.

No v3 wire encoding is accepted yet. The current production app remains CHA-X/2 until schema/conformance work is stable and benchmarked.

---

# Cross-chat rule

When another chat discusses any of these topics:

- CHA-X
- AI専用言語
- AI間専用言語
- internal IR
- CHA-X/3
- CHA-X拡張
- Agent間通信
- Local AI OS internal protocol

it should read this file after `FOLD_LOCALAI_PROJECT_HUB.md` and `docs/FOLD_LOCALAI_CURRENT_STATE.md`.

For implementation status, CURRENT_STATE wins.

For the original baseline rules, `CHA_X_DESIGN.md` remains useful.

For the accepted evolution direction and version-roadmap changes, this document wins over older speculative roadmap text.


---

# 21. CHA-X/PL programming-language layer — 2026-09-18

A later explicit product direction adds **CHA-X/PL** as a separate programming-language/compiler layer for machine-generated apps, games, agents and automation.

This does **not** revoke the core lesson in section 6. Core CHA-X semantic IR/wire must remain small, typed and deterministic. Programmability lives above it:

`CHA-X/PL Program IR -> verified CXB bytecode/AOT -> typed core CHA-X capability calls -> Validator/Router/Executor`

Human-friendly source syntax is optional/debug-only. External effects remain default-deny capability calls. The bootstrap normative document is `fold-localai/docs/CHA_X_LANGUAGE_V0_1.md`; the initial machine-readable ISA is `fold-localai/spec/chax_pl_isa_v0_1.json`.


---

# 22. Game Runtime / AI Playtest target — 2026-09-20

CHA-X/PL is also an accepted programming-language foundation for original games.

The game path does **not** move rendering/physics/audio into core CHA-X. The architecture is:

`AI Planner -> CHA-X/PL -> typed Game HIR/IR -> Engine Bridge -> native game engine`

Long-term acceptance target:
- original polished 2D side-scrolling platformer generation;
- typed scene/entity/physics/animation/camera/tile/audio/gameplay-event IR;
- deterministic replay/playtest telemetry;
- Verifier/Judge-assisted defect and difficulty analysis;
- bounded automatic patch/re-run loop;
- Android/PC builds;
- no raw shell, arbitrary engine script, arbitrary native code or arbitrary file/network authority.

The detailed normative long-term roadmap is `fold-localai/docs/CHA_X_GAME_RUNTIME_ROADMAP.md`.

This goal must not delay the language-core freeze unnecessarily. Game functionality should prefer typed libraries/IR/contracts above the stable CHA-X/PL core. Add a core opcode only when a required primitive is proven impossible to express safely with existing typed mechanisms.
