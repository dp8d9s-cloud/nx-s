# CHA-X

Compact Hidden Agent eXchange

## Status

This document is the current design source of truth for CHA-X integration into Fold LocalAI.

Primary goal: remove unnecessary natural-language generation/parsing from agent-to-agent traffic while preserving explicit validation and a deterministic execution boundary.

CHA-X is not a secret language. It is a compact semantic IR + delta protocol + allowlisted executor interface.

## Pipeline

Human Japanese
-> Planner (ChatGPT or Fold LocalAI)
-> CHA-X/1 IR
-> optional local Qwen transform/decision
-> CHA-X delta/result
-> Validator
-> Action Registry
-> Executor Adapter
-> ADB / Tasker / Termux / SSH / PC

The LLM never emits raw shell/ADB/SSH commands for execution. It selects an allowlisted Action ID and typed arguments only.

## Modes in Fold LocalAI

- NORMAL: current Japanese assistant behavior, memories, web grounding, conversational output.
- CHA-X: compact machine protocol. No natural-language assistant prose, no Markdown, no freeform execution strings.

In CHA-X mode, Japanese human input may be accepted at the UI boundary, but model output must be valid CHA-X. If input already matches CHA-X/1, it is parsed directly.

## CHA-X/1 wire format

Canonical wire format is ASCII-first:

`v1;i1;t1;aZ`

Fields are semicolon-separated. No spaces. Unknown fields are rejected in strict mode.

Fields:

- `v` version
- `i` intent
- `t` target
- `a` action/arguments payload
- `r` result
- `c` confidence, exactly two uppercase hex digits 00..FF
- `n` next Action ID, optional
- `d` state delta, canonical wire alias for conceptual `Δ`

The UI/log layer may display `Δ`, but wire-level CHA-X/1 uses `d` to avoid tokenizer-dependent Unicode overhead.

### Intents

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

### Results

- `0` OK
- `1` FAIL
- `2` RETRY
- `3` UNKNOWN
- `4` BLOCKED

### Targets

- `0` SYSTEM
- `1` ADB
- `2` APP
- `3` UI
- `4` FILE
- `5` SSH
- `6` PC
- `7` NETWORK
- `8` TASKER

### Device symbols

Initial registry:

- `Z` Galaxy Z Fold 8

More devices must be registry entries, not freeform names.

## Action payload

For intents that execute a deterministic operation, `a` starts with a 2-digit uppercase hex Action ID.

Examples:

- `i6;t1;a14` -> execute Action ID 0x14 against ADB target
- `i2;t2;a01` -> open app registry ID 0x01

Optional typed arguments may follow as comma-separated registry values. Freeform shell text is forbidden.

Example shape:

`v1;i6;t8;a21,Z`

The validator checks the Action ID schema before the executor sees it.

## Delta format

Only changed state is returned.

Examples:

- `r0;cFF;d=adb:1`
- `r0;cFF;d=fg:01`

No unchanged state is resent.

Initial delta keys are allowlisted. Suggested keys:

- `adb` ADB reachable state
- `fg` foreground app registry ID
- `net` network state registry value
- `tsk` Tasker task result registry value

Delta values are typed by key. Unknown keys are rejected.

## Strict rules

CHA-X mode:

1. Must not return natural-language prose.
2. Must not return Markdown.
3. Must not return explanations.
4. Must not resend unchanged state.
5. Unknown values must not be guessed.
6. Invalid or insufficient information returns UNKNOWN/BLOCKED, not a fabricated value.
7. The LLM must not generate raw ADB/SSH/shell commands for execution.
8. The LLM selects only Action IDs and typed arguments.
9. Executor mapping is deterministic and allowlisted.
10. Validator runs before any side effect.

## Fold LocalAI architecture

Add these components:

### `ChaXMode`

Enum:

- NORMAL
- CHAX

Stored in app preferences. UI switch can live in the top bar/status card.

### `ChaXFrame`

Typed data model for parsed CHA-X/1 fields.

### `ChaXCodec`

Responsibilities:

- parse wire text
- serialize canonical order
- reject duplicate/unknown fields in strict mode
- normalize only explicitly supported compatibility forms

Canonical output field order:

`v;i;t;a;r;c;n;d`

Omit absent fields.

### `ChaXValidator`

Checks:

- version
- enum membership
- required fields for each intent/result
- Action ID exists
- Action ID target matches `t`
- argument count/type/range
- delta key allowlist and types
- no raw command characters/strings in executable payloads
- confidence is `00..FF`

Validation failure is represented as compact CHA-X, e.g. `v1;r4;c00` or `v1;r3;c00` depending on cause.

### `ChaXActionRegistry`

Static mapping owned by application code.

Each action declares:

- Action ID
- target
- argument schema
- side-effect class
- executor route
- optional confirmation policy

No action string is taken from model output.

### `ChaXExecutor`

Interface only. Implement adapters incrementally.

Initial executor should be `DryRunExecutor` plus read-only/safe actions. Do not start with arbitrary ADB or SSH.

Future adapters:

- Tasker adapter
- Termux adapter
- Android local app adapter
- PC bridge adapter
- SSH adapter

### `ChaXSessionState`

Keeps the last known compact state so only differences are emitted.

`apply(newState) -> delta`

No LLM required for deterministic delta calculation.

### `ChaXMetrics`

Per request capture:

- mode
- TTFT ms
- total response ms
- generated stream piece/token count
- output chars/bytes
- validation pass/fail
- repair retry count
- executor time ms

Do not mix model generation time with executor time.

## NativeAiClient integration

Current NORMAL path must remain unchanged.

Add a separate CHA-X branch to `ask()` rather than layering CHA-X rules into the existing Japanese system prompt.

Recommended shape:

`ask(prompt, mode = NORMAL)`

For CHA-X:

1. load model
2. skip conversational history bootstrap by default
3. skip prose-oriented long-term memory injection unless explicitly converted to structured state
4. use a very small CHA-X system prompt
5. use a short `predictLength` target (start around 32)
6. collect output and metrics
7. strip thinking
8. parse with `ChaXCodec`
9. validate
10. if invalid, one compact repair retry maximum
11. if still invalid, return compact UNKNOWN/BLOCKED
12. if execution is enabled, pass validated Action ID to executor
13. calculate deterministic delta
14. return only canonical CHA-X wire output

Important: no previous assistant prose should be injected into CHA-X mode. Session context should be compact registry state only.

## Output constraint strategy

Phase 1 uses prompt + strict parser + at most one repair retry.

If the current Android llama.cpp wrapper later exposes grammar constraints, add a CHA-X GBNF grammar. Parser validation remains mandatory even with grammar-constrained decoding.

## Initial safe action registry

Start with read-only or reversible actions only. Exact mappings are executor-specific and must be implemented as constants in code.

Suggested first benchmark actions:

- Action `14`: ADB_STATUS / connectivity check (read-only)
- Action `15`: FOREGROUND_APP_READ (read-only)
- Action `01`: OPEN_APP for one pre-registered app, reversible via BACK/CLOSE
- Action `16`: DEVICE_BASIC_STATE_READ (read-only)

Do not map any Action ID to arbitrary `shell`, `exec`, `ssh <freeform>`, file deletion, package uninstall, settings mutation, or privilege escalation.

## Benchmark plan

Compare NORMAL vs CHA-X for the same semantic tasks.

Minimum metrics:

- TTFT
- total response time
- generated token/piece count
- output bytes
- validation success rate
- semantic success rate

Test set:

1. Fold 8 ADB status check
2. foreground app read
3. ANA Pocket open (registered app ID only)
4. BACK
5. one Tasker read-only status action

Run each multiple times after warm model load. Separate cold-load latency from warm inference latency.

Expected win: output-generation time and tokens should drop sharply in CHA-X mode. Input prompt savings come from removing conversation history/prose context and using compact session state.

## Version roadmap

### CHA-X/1

Compact semantic IR, strict parser/validator, Action Registry, mode switch, metrics, dry-run/safe executor.

### CHA-X/2

State synchronization and explicit delta protocol. Sequence/ack IDs may be added if required by real transports.

### CHA-X/3

Optional embedding/vector-assisted routing. Vectors never replace validator/action registry boundaries.

## First implementation release

Target Fold LocalAI version: `v0.7.0-cha-x1`.

Scope:

1. NORMAL/CHA-X mode toggle
2. `ChaXFrame`, `ChaXCodec`, `ChaXValidator`
3. static `ChaXActionRegistry`
4. `DryRunExecutor`
5. separate short CHA-X inference path
6. TTFT / total / output-token-piece metrics
7. built-in benchmark screen or command

No real ADB/SSH mutation in the first release. Real execution follows only after validator and benchmark tests pass.
