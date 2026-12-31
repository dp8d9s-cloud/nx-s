# CHA-X Semantic Adapter

Updated: 2026-09-15 JST

## Purpose

Keep natural language only at the human-facing boundary while internal agent/tool traffic remains compact CHA-X.

Canonical path:

`Human text / voice -> Local Compiler -> CHA-X -> Validator -> Executor/Agent -> CHA-X -> Local Renderer -> human-facing text when needed`

## Compiler policy

- Parse native CHA-X directly when the caller already speaks CHA-X.
- Compile only high-confidence, allowlisted natural-language requests deterministically.
- Unknown or ambiguous natural language falls through to the constrained Qwen CHA-X compiler.
- The compiler emits typed CHA-X fields / Action IDs only; never raw ADB, shell, SSH, or arbitrary executable text.

Current deterministic examples include:

- Fold 8 ADB status -> `v2;i1;t1;aZ`
- foreground app read -> `v2;i4;t3`
- device/battery state read -> `v2;i4;t0`
- registered app 01 open -> `v2;i2;t2;a01`

## Renderer policy

The renderer is presentation-only and must never alter execution semantics.

Known deltas can be rendered without an LLM, for example:

- `pc:1` -> `PC接続中`
- `adb:1` -> `ADB接続中`
- `adb:0` -> `ADB未接続`
- `bat:77` -> `バッテリー77%`
- `fg:FL` -> `前面アプリ: Fold LocalAI`

If a result is successful but carries no delta, render `状態変化なし` when a human-facing summary is requested.

Unknown keys/values are preserved literally rather than guessed.

## Internal-traffic rule

Do not render CHA-X back to Japanese between agents merely for transport.

Good:

`Planner -> CHA-X -> PC/Tasker/Quantum -> CHA-X`

Bad:

`Planner -> CHA-X -> Japanese -> another agent -> Japanese -> CHA-X`

## Future adapters

The same CHA-X IR should be targeted by:

- Japanese text adapter
- voice adapter
- Tasker adapter
- ADB/PC adapter
- Quantum Router/tool adapter

Each adapter translates only at its external boundary. CHA-X remains the common internal semantic representation.
