# CHA-X/PL Game Runtime Roadmap

Status: long-term accepted direction, not yet deployed

Current bootstrap state (2026-09-22): G0 typed Game IR / reference Engine Bridge foundation is **bootstrap_accepted_not_deployed** and G1/G2 trusted Godot paths remain **native_engine_accepted_not_deployed**. G3/G4/G5/G6 and G7 phase 1-16 remain accepted, including real Fold-8 gameplay, fixed-slot persistence, direct visible/touch gameplay, original rich visual foundation and stage-specific continuity. G7 phase 17 is now **fold8_sprite_fx_accepted_cleaned_not_deployed**: typed original `forest_runner_atlas_v1` / `thorn_guard_atlas_v1` animation atlases, foreground depth <=8 nodes, point lights <=2 and post-FX <=7 are layered above accepted phase-16 continuity without changing gameplay authority. SpriteFxProfileID `46b511f3626ec4a2d837932f035829492fd5d89d562dd04d7e720389a272fd6f`; SpriteFxShapeID `40ede1d0145773d0cdf2df1e52c02ae98c55c63d9a9551d03c85a0abcabe9381`. Fresh real Godot 4.7.2 revalidation produced 133.1 fps average / 6.9 ms p95; accepted Fold-8 evidence produced 109.3 fps average / 8.3 ms p95, APK SHA `393d0a468640c2a9c92bbc83cb5570fb98e1c8b555b86ac067610b9b257f2888`, screenshot SHA `c75a8f5e528c0d18d13d7b29e4673db96c9c27e99506e67cf7766695cc0c06b4`, and Device EvidenceID `ebd1a955ced5463064a8356d069a819c2031811b629fb7542cdbe819dd002b54`. Focused phase-17 tests are 53/53 PASS and latest full CHA-X/PL discovery is 1048/1048 PASS. Next milestone is G7 phase 18 original authored environment/character art-pack + boss presentation polish while preserving zero-permission Android isolation, accepted semantics and the >=30 fps / <=50 ms p95 Fold-8 budget. Deferred fresh-process/cold-restart persistence remains mandatory before deployment.

Canonical G0 contract:
- `fold-localai/spec/chax_game_ir_g0_v0_1.json`
- `fold-localai/tools/chax_pl_game_ir.py`
- `fold-localai/tools/test_chax_pl_game_ir.py`
- `fold-localai/spec/chax_godot_bridge_g0_v0_1.json`
- `fold-localai/tools/chax_pl_godot_bridge.py`
- `fold-localai/tools/test_chax_pl_godot_bridge.py`
- `fold-localai/spec/chax_godot_acceptance_g0_v0_1.json`
- `fold-localai/tools/chax_pl_godot_acceptance.py`
- `fold-localai/tools/test_chax_pl_godot_acceptance.py`

The bootstrap uses integer fixed-unit state, canonical GameID/ReplayID hashing, typed scene/entity/role IDs, deterministic input ordering, and a bounded reference bridge. The Godot-compatible generator emits fixed trusted project/scene/GDScript templates plus canonical typed manifests; game content cannot supply executable engine code or resource paths. Production rendering/physics/audio/input remain native-engine responsibilities, and real-engine acceptance requires an actual authorized Godot runtime.

## Goal

Enable CHA-X/PL to generate, execute, test and iteratively repair polished 2D action-platform games through a typed Game IR while preserving the existing default-deny authority model.

Target experience is a high-quality original 2D side-scrolling platformer with the systemic richness of classic console platformers. The target is architectural capability, not reproduction of proprietary game code/assets/characters.

## Architecture

```text
AI Planner / Game Designer
        |
     CHA-X/PL
        |
   Typed Game HIR
        |
     Game IR
        |
+-------+--------+
|                |
Verifier      Playtest Agent
|                |
+-------+--------+
        |
 Engine Bridge
        |
 Godot reference runtime / Android-PC native runtime
        |
 Render / Physics / Audio / Input
```

CHA-X remains the planning/programming/control layer. Frame rendering, collision solving, audio mixing and low-level input polling remain native engine responsibilities.

## Authority rule

Game support does not broaden general CHA-X authority.

AI-generated game programs may reference only registry-known:
- asset IDs
- scene/entity IDs
- typed component operations
- typed physics/gameplay parameters
- typed audio/animation commands
- allowlisted save/load slots

Raw shell, raw engine scripting, arbitrary file paths, arbitrary network access and arbitrary native code remain forbidden.

## Game IR bootstrap domains

1. Scene / entity
   - SPAWN_ENTITY
   - DESPAWN_ENTITY
   - SET_PARENT
   - CHANGE_SCENE

2. Transform / movement
   - SET_POSITION
   - SET_VELOCITY
   - APPLY_IMPULSE
   - SET_FACING

3. Collision / physics
   - collider shape IDs
   - collision layer/mask IDs
   - grounded/contact events
   - one-way platforms
   - slopes and moving platforms

4. Animation
   - PLAY_ANIMATION
   - SET_ANIMATION_SPEED
   - animation-finished event

5. Camera
   - FOLLOW_ENTITY
   - clamp bounds
   - look-ahead
   - screen shake

6. Tile/world
   - typed tilemap chunk
   - typed spawn marker
   - checkpoint
   - hazard
   - collectible

7. Audio
   - PLAY_SFX
   - PLAY_MUSIC
   - STOP/FADE
   - bus/volume IDs only

8. Gameplay events
   - player state
   - enemy state
   - damage/death
   - collectible
   - checkpoint
   - goal/level complete

## Determinism model

- simulation-facing CHA-X logic runs on fixed logical ticks;
- rendering may run independently at engine frame rate;
- Game IR events use deterministic IDs/order;
- random generation uses explicit seeded RNG state;
- playtest replays record input/event traces;
- generated level/gameplay changes are versioned and reproducible.

## Reference engine strategy

Reference bridge: Godot-compatible typed runtime adapter.

The bridge is replaceable. CHA-X Game IR must not encode Godot-specific object paths or free-form scripts. Engine-specific translation remains below the typed bridge.

## Milestones

### G0 — one-screen platformer
- player spawn
- left/right
- jump
- gravity
- collision
- one enemy
- goal
- deterministic restart

Acceptance: generated from typed Game IR, playable without raw engine script generation.

### G1 — scrolling stage
- camera follow/look-ahead
- multi-screen tilemap
- moving platforms
- checkpoints
- hazards
- collectibles

### G2 — richer action
- enemy state machines
- damage/invulnerability
- bounce/stomp interactions
- multiple animation states
- SFX/music

### G3 — Game HIR compiler
- higher-level PLAYER/ENEMY/PLATFORM/HAZARD/STAGE nodes
- compiler lowers Game HIR to typed Game IR
- reusable verified templates

### G4 — AI level authoring
- specialist-generated stage graph
- OR-Tools-assisted placement/budget constraints
- SymPy/Z3 validation for deterministic geometry/rules
- asset-manifest-safe selection

### G5 — automated playtest loop
- deterministic bot/replay input
- telemetry capture
- stuck/death/failure detection
- Verifier/Judge scoring
- difficulty/flow metrics
- automatic bounded patch proposal

### G6 — self-improving game build loop
```text
Design -> Compile -> Run -> Playtest -> Verify -> Patch -> Re-run
```

The loop may modify only typed Game HIR/IR and registry-known assets/parameters. Every revision is diffable and reversible.

### G7 — polished multi-stage platformer
- multiple levels/worlds
- boss/state-machine support
- save/checkpoint
- richer animation/audio
- performance profiling
- Android packaging
- deterministic regression playtests

## Performance boundary

Do not put per-pixel rendering or general physics integration in CHA-X bytecode.

Target split:
- engine/native: frame loop, render, physics broadphase/narrowphase, audio, input sampling
- CHA-X: gameplay state decisions, typed event handling, stage logic, AI authoring, verification, orchestration

## Relationship to language freeze

Game support must be implemented mostly as typed libraries/IR/contracts above the stable CHA-X/PL core. Language-core v1.0 freeze should not wait for every Game IR feature.

If a missing primitive is discovered, first prove it cannot be expressed safely through existing typed data/calls before adding a new core opcode.

## Success criterion

CHA-X/PL can generate an original multi-stage 2D side-scrolling platformer, run it on Android/PC, automatically playtest it, identify bounded defects/difficulty issues, propose typed patches, rerun verification, and produce a reproducible accepted build without granting raw shell/native authority.
