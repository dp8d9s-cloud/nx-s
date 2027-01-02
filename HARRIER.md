# NX Harrier (2026-12-31, v2)

A Space Harrier-style pseudo-3D shooter written entirely in NX-S.
Live at https://nxs-demo.dp8d9s.workers.dev/harrier

## Architecture
- The browser loads the NX-S runtime as an ES module from a
  dedicated Worker (https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs,
  CORS *). The game source is fetched from the same Worker
  (/harrier.nxs) instead of being embedded in the page, and image
  assets live there too (/assets/<name>) — the nxs-demo deploy
  channel has a ~128 KB argument limit, so the main bundle only
  carries the site program and the game page's JS shim.
- Per logic tick (60 Hz), the JS shim calls
  runProgram(gameSource, {cap}) where capability (7,20) returns
  [stateList, inputBits, frameNo]. The program mutates the state
  list in place (via v2.18 LIST_SET) and returns a flat
  draw-command list. The shim only draws, reads input, and plays
  audio. The 30 FPS mode renders every other tick; the logic is
  identical (all speeds/timers are tuned for 60 Hz ticks).
- Draw commands: 1=rect(x,y,w,h,c), 2=circle(x,y,r,c),
  3=line(x1,y1,x2,y2,c,w), 4=glyph(chr,x,y,size,c),
  5=image(assetId,x,y,w,h). Palette of 16 synthwave colors
  lives in the shim.
- SFX: state[12] carries a per-frame sound code (1 shoot,
  2 explosion, 3 hit, 4 game over, 5 power-up, 6 stage/boss
  clear); the shim plays WebAudio beeps plus a synthwave BGM
  loop (bass + arpeggio, toggleable). Screen shake reads
  state[16]. Best score persists in localStorage (state[15],
  preserved across resets by the program).

## Image assets (draw command 5)
- The game emits cmd 5 with a numeric asset id; the shim's
  ASSETS manifest maps id -> URL and preloads each image.
  Loaded images are drawn with drawImage; a missing or failed
  asset falls back to vector art in the shim, so the game
  never breaks without it (id 2 -> dark fill, id 3 -> simple
  vector ship, other ids -> concentric circles).
- Delivery: small assets are inlined in the runtime Worker
  (boss.svg, a legacy placeholder, still served). The photo-
  scale assets exceed the ~128 KB deploy-payload limit, so
  they are stored as base64 chunks in the Cloudflare KV
  namespace "nxs-assets" (id in build_runtime.py) and served
  by the runtime Worker through its ASSETS_KV binding,
  edge-cached via caches.default. To swap an asset: re-upload
  its chunks to KV under the same file name (chunk keys
  "<file>:<i>" plus "<file>:meta"), and only if the file name
  changes, update the shim's ASSETS entry and redeploy.

| id | content | file | delivery |
|----|---------|------|----------|
| 1 | boss | boss.webp (554x614) | KV |
| 2 | background: sunset rocky coast (photo) | bg_coast.jpg (1920x1080) | KV |
| 3 | hero (flying man with cannon) | hero.webp (720x223) | KV |
| 4 | enemy type 1 floater | enemy_floater.webp (380x177) | KV |
| 5 | enemy type 2 charger | enemy_charger.webp (380x218) | KV |
| 6 | enemy type 3 tree (ground) | enemy_tree.webp (380x373) | KV |
| 7 | enemy type 4 rock (ground) | enemy_rock.webp (380x368) | KV |
| 8 | enemy type 5 weaver | enemy_weaver.webp (380x149) | KV |

- Background: the photo is drawn first each frame, slightly
  larger than the screen (1008x568 at y=-14), with a small
  parallax from the player X (x = -48..0). The vector sky,
  sun, mountains and ground fill were removed; the perspective
  ground lines remain over the photo as a speed grid, tinted
  by the stage theme color.
- Hero: drawn as asset 3 at 130x40 (aspect preserved),
  offset so the cannon muzzle sits at the bullet spawn
  projection; the vector flame is gone (the sprite has one).
- Enemies: drawn as assets 4-8 with heights equal to the old
  vector display size and widths from each sprite's aspect
  ratio; hitboxes and sizes are unchanged. Tree/rock feet
  stay on the ground line (projy of y=0), as before.
- PWA: /manifest.webmanifest, /sw.js and /icon.svg are served
  by the nxs-demo Worker's fetch handler (same-origin, as
  required); the game page registers the service worker and
  can be added to a phone home screen (fullscreen, any
  orientation).

## Game systems (all NX-S)
- Stages: 20 stage-kills advance the stage (banner shown).
  Each stage cycles a background color theme (4 themes) and
  raises enemy speed, spawn rate, fire rate and (from stage 6)
  enemy HP.
- Boss: every 3rd stage is a boss stage. The boss approaches,
  strafes, bobs and fires 3-way spread shots; normal spawns
  stop. HP bar in the HUD. Defeat pays 1000 + 250/stage,
  advances the stage and always drops a power-up.
- Power-up: 12% drop from kills (guaranteed from bosses).
  Flying item; pickup grants 15 s of twin shot (two parallel
  bullets) with a HUD countdown.

## State layout (320 ints)
0 PX, 1 PY, 2 LIVES, 3 SCORE, 4 FRAME, 5 SCROLL, 6 fire CD,
7 INVULN, 8 PHASE (0 title / 1 play / 2 over), 9 SPAWNT,
10 RNG, 12 SFX, 13 WAVE (= stage-1 capped 8, legacy),
14 KILLS, 15 BEST, 16 SHAKE, 17 STAGE, 18 stage kills,
19 power-up timer, 20-25 boss (HP, X, Y, Z, T, MAXHP;
boss stage while MAXHP > 0), 26-29 item (act, X, Y, Z),
30 stage banner timer.
Enemies: base 32, stride 8, 14 slots (act, type, x, y, z, hp,
t, vx); types 1 floater, 2 charger, 3 tree, 4 rock, 5 weaver.
Player bullets: base 160 stride 4 x10. Enemy bullets: base 208
stride 4 x10. Particles: base 256 stride 5 x12 (screen space).

## Build & deploy
- tools/build_harrier.py -> harrier.nxs; tools/build_site.py
  -> site.nxs; tools/build_bundle.py -> worker_bundle.mjs
  (nxs-demo); tools/build_runtime.py -> runtime_worker.mjs
  (nxs-runtime); tools/deploy.py [runtime|site|all] deploys
  via the Cloudflare connector and refuses payloads over
  130,000 bytes (site payload at v2: 127,827).

## Verification
- Headless playtest (node, real runtime): title/start/stage
  advance/boss spawn, approach, spread fire, bullet damage,
  boss kill + stage advance + item drop/power-up pickup/twin
  shot/crash/game-over/restart all pass; cmd 5 is emitted for
  the boss with a square w/h; 7200-tick random-input soak with
  zero traps; ~3.7 ms per tick.
- Production E2E: the game source extracted via the live page
  is byte-identical to the built source and plays under the
  live runtime; the placeholder boss asset serves 200
  image/svg+xml; all site routes return 200.
- Full suite: 489 PASS (skip 26).
- Real-art round (2026-12-31): headless playtest 29/29 PASS
  (bg image is the first draw command on title and play
  frames, parallax follows player X, hero cmd [5,3] at
  130x40, all five enemy types emit [5,4]-[5,8] with sprite
  aspect preserved, boss emits [5,1], 7200-tick auto-aim
  soak with no traps and kills scored, game-over/restart).
  Production E2E repeated with live bytes: all 8 KV assets
  return 200 with the correct content type and SHA-256
  identical to the local files; production game source is
  byte-identical and passes the same playtest. Site deploy
  payload is now 128,323 bytes (limit ~130,000) — headroom
  is nearly gone; further shim growth needs more splitting.
