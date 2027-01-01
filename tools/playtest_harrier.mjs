// NX Harrier headless playtest — 40 checks against PRODUCTION bytes.
//
// Rebuilt in Round 16 (the Round 13 original was never saved to the
// workspace and was lost). Fetches the game source and the runtime
// from the nxs-runtime Worker exactly as the browser page does, then
// drives the game through the same shim protocol (cap (7,20) ->
// [state, inputBits, frameNo]; state is a 320-int list the program
// mutates in place). Run after any runtime or game change:
//
//   node playtest_harrier.mjs
//
// Overrides: HARRIER_NXS_URL / HARRIER_RUNTIME_URL (e.g. local files
// via file:// URLs). Exit code 0 iff all 40 checks pass.
import { writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { createHash } from "crypto";

const NXS_URL = process.env.HARRIER_NXS_URL ||
  "https://nxs-runtime.dp8d9s.workers.dev/harrier.nxs";
const RUNTIME_URL = process.env.HARRIER_RUNTIME_URL ||
  "https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs";

const srcText = await (await fetch(NXS_URL)).text();
const runtimeText = await (await fetch(RUNTIME_URL)).text();
const rtPath = join(tmpdir(),
  "nxharrier_runtime_" +
  createHash("sha256").update(runtimeText).digest("hex").slice(0, 12) +
  ".mjs");
writeFileSync(rtPath, runtimeText);
const { runProgram } = await import(rtPath);
const SRC = srcText.trim();

// ---- shim (mirrors the /harrier page in build_site.py) ----
function makeGame(seed = 1234567, best = 0) {
  const state = new Array(320).fill(0);
  state[10] = seed;
  state[15] = best;
  let frame = 0, input = 0;
  const cap = (ns, act) => {
    if (ns === 7 && act === 20)
      return { __result: true, value: [state, input, frame],
               code: 0, confidence: 255, delta: {} };
    throw new Error("cap " + ns + "/" + act);
  };
  return {
    state,
    setInput(b) { input = b; },
    step(n = 1) {
      let draw = [];
      for (let i = 0; i < n; i++) {
        frame++;
        draw = runProgram(SRC, { cap, maxSteps: 200000 });
      }
      return draw;
    },
  };
}

// state indices (HARRIER.md / build_harrier.py)
const PX = 0, PY = 1, LIVES = 2, SCORE = 3, FRAME = 4, SCROLL = 5,
      INVULN = 7, PHASE = 8, RNG = 10, SFX = 12, KILLS = 14, BEST = 15,
      STAGE = 17, SKILLS = 18, PUPT = 19, BOSSHP = 20, BOSSX = 21,
      BOSSY = 22, BOSSZ = 23, BOSSMAX = 25, IACT = 26, IX = 27, IY = 28,
      STAGET = 30;
const EB = 32, BB = 160, XB = 208, PB = 256;
const BIT = { L: 1, R: 2, U: 4, D: 8, FIRE: 16, START: 32 };

const activeSlots = (g, base, stride, n) => {
  const out = [];
  for (let i = 0; i < n; i++)
    if (g.state[base + i * stride] !== 0) out.push(i);
  return out;
};
const enemies = (g) => activeSlots(g, EB, 8, 14);
const bullets = (g) => activeSlots(g, BB, 4, 10);

function drawWellFormed(d) {
  let i = 0;
  while (i < d.length) {
    const op = d[i];
    if (op === 1) { if (d[i + 5] < 0 || d[i + 5] > 15) return false; i += 6; }
    else if (op === 2) { if (d[i + 4] < 0 || d[i + 4] > 15) return false; i += 5; }
    else if (op === 3) { if (d[i + 5] < 0 || d[i + 5] > 15) return false; i += 7; }
    else if (op === 4) { if (d[i + 5] < 0 || d[i + 5] > 15) return false; i += 6; }
    else if (op === 5) { i += 6; }
    else return false;
  }
  return i === d.length;
}

function startPlay(g) { g.setInput(BIT.START); g.step(1); g.setInput(0); }
function plantEnemy(g, slot, type, x, y, z) {
  const b = EB + slot * 8;
  g.state[b] = 1; g.state[b + 1] = type;
  g.state[b + 2] = x; g.state[b + 3] = y; g.state[b + 4] = z;
}
function shootDown(g, slot) {
  const b = EB + slot * 8;
  g.state[b + 2] = g.state[PX]; g.state[b + 3] = g.state[PY];
  g.state[b + 4] = 300;
  const sc = g.state[SCORE];
  let killFrameDraw = null;
  g.setInput(BIT.FIRE);
  for (let i = 0; i < 240 && g.state[SCORE] === sc; i++) {
    g.step(1);
    if (g.state[SCORE] !== sc) killFrameDraw = true;
  }
  g.setInput(0);
  return g.state[SCORE] > sc;
}
function hitPlayer(g) {
  g.state[INVULN] = 0;
  plantEnemy(g, 0, 1, g.state[PX], g.state[PY], 60);
  for (let i = 0; i < 150 && g.state[INVULN] === 0 && g.state[PHASE] === 1; i++)
    g.step(1);
}

// ---- check bookkeeping ----
let nCheck = 0, nFail = 0;
function check(name, cond, detail = "") {
  nCheck++;
  if (!cond) nFail++;
  console.log(`${cond ? "PASS" : "FAIL"} ${String(nCheck).padStart(2)} ${name}` +
              (detail ? ` — ${detail}` : ""));
}

// ============ boot / title ============
check("production game source fetched (>= 15000 chars)",
      SRC.length >= 15000, `${SRC.length} chars`);
let g = makeGame();
let draw = null, bootErr = null;
try { draw = g.step(1); } catch (e) { bootErr = e; }
check("first frame executes without trap", bootErr === null && Array.isArray(draw));
check("initial phase is title (0)", g.state[PHASE] === 0);
check("title draw list is well-formed", draw !== null && drawWellFormed(draw),
      draw ? `${draw.length} numbers` : "no draw");
check("title draw list is non-trivial (>= 100 numbers)",
      draw !== null && draw.length >= 100);
const frameAtTitle = g.state[FRAME];
g.step(120);
check("title idle 120f: phase stays 0, frame counter advances",
      g.state[PHASE] === 0 && g.state[FRAME] > frameAtTitle,
      `frame ${frameAtTitle} -> ${g.state[FRAME]}`);

// ============ start ============
startPlay(g);
check("start bit enters play phase (1)", g.state[PHASE] === 1);
check("run starts with 3 lives, stage 1",
      g.state[LIVES] === 3 && g.state[STAGE] === 1);
check("run starts with score 0, kills 0",
      g.state[SCORE] === 0 && g.state[KILLS] === 0);

// ============ movement ============
const px0 = g.state[PX];
g.setInput(BIT.L); g.step(30); g.setInput(0);
check("left input moves player left", g.state[PX] < px0, `${px0} -> ${g.state[PX]}`);
const px1 = g.state[PX];
g.setInput(BIT.R); g.step(30); g.setInput(0);
check("right input moves player right", g.state[PX] > px1, `${px1} -> ${g.state[PX]}`);
const py0 = g.state[PY];
g.setInput(BIT.U); g.step(30); g.setInput(0);
check("up input moves player up", g.state[PY] > py0, `${py0} -> ${g.state[PY]}`);
const py1 = g.state[PY];
g.setInput(BIT.D); g.step(30); g.setInput(0);
check("down input moves player down", g.state[PY] < py1, `${py1} -> ${g.state[PY]}`);
g.setInput(BIT.L); g.step(900); g.setInput(0);
const pxL = g.state[PX];
g.setInput(BIT.R); g.step(1800); g.setInput(0);
const pxR = g.state[PX];
g.setInput(BIT.U); g.step(900); g.setInput(0);
const pyU = g.state[PY];
g.setInput(BIT.D); g.step(900); g.setInput(0);
const pyD = g.state[PY];
check("position clamps: PX in [-9200, 9200], PY in [0, 6800]",
      pxL === -9200 && pxR === 9200 && pyU === 6800 && pyD === 0,
      `px ${pxL}/${pxR}, py ${pyU}/${pyD}`);

// ============ firing ============
g = makeGame(); startPlay(g);
g.setInput(BIT.FIRE); g.step(3);
check("fire spawns a bullet within 3 frames", bullets(g).length >= 1,
      `${bullets(g).length} active`);
let sfxShoot = false;
{
  const g2 = makeGame(); startPlay(g2);
  g2.setInput(BIT.FIRE);
  for (let i = 0; i < 30 && !sfxShoot; i++) {
    g2.step(1);
    if (g2.state[SFX] === 1) sfxShoot = true;
  }
  g2.setInput(0);
}
check("shoot SFX code 1 is emitted while firing", sfxShoot);
const b0 = bullets(g)[0], bz0 = g.state[BB + b0 * 4 + 3];
g.step(10); g.setInput(0);
check("bullet travels forward (z increases)",
      bullets(g).length >= 1 && g.state[BB + b0 * 4 + 3] > bz0,
      `z ${bz0} -> ${g.state[BB + b0 * 4 + 3]}`);

// ============ enemies ============
let spawned = false;
for (let i = 0; i < 600 && !spawned; i += 30) {
  g.step(30);
  if (enemies(g).length) spawned = true;
}
check("enemies spawn during play (within 600f)", spawned);
let approached = false;
{
  const e = enemies(g)[0];
  if (e !== undefined) {
    const z0 = g.state[EB + e * 8 + 4];
    for (let i = 0; i < 60; i++) g.step(1);
    approached = g.state[EB + e * 8] !== 0 &&
                 g.state[EB + e * 8 + 4] < z0;
  }
}
check("spawned enemy approaches (z decreases over 60f)", approached);

// ============ combat ============
{
  if (!enemies(g).length) plantEnemy(g, 0, 1, g.state[PX], g.state[PY], 900);
  const slot = enemies(g)[0];
  const k0 = g.state[KILLS];
  const killed = shootDown(g, slot);
  check("shooting an enemy down raises score and kills",
        killed && g.state[KILLS] === k0 + 1,
        `score ${g.state[SCORE]}, kills ${k0} -> ${g.state[KILLS]}`);
  check("kill produces explosion particles",
        activeSlots(g, PB, 5, 12).length >= 1,
        `${activeSlots(g, PB, 5, 12).length} active`);
}
{
  const l0 = g.state[LIVES];
  hitPlayer(g);
  check("enemy contact costs 1 life, sets invuln 200 and hit SFX 3",
        g.state[LIVES] === l0 - 1 && g.state[INVULN] === 200 &&
        g.state[SFX] === 3,
        `lives ${l0} -> ${g.state[LIVES]}, invuln ${g.state[INVULN]}`);
  const l1 = g.state[LIVES];
  plantEnemy(g, 1, 1, g.state[PX], g.state[PY], 60);
  g.step(30);
  check("invulnerability blocks an immediate second hit",
        g.state[LIVES] === l1 && g.state[INVULN] > 0);
}

// ============ game over / restart ============
{
  const g3 = makeGame(1234567, 12345);
  startPlay(g3);
  g3.state[SCORE] = 500;
  g3.state[LIVES] = 0;
  hitPlayer(g3);
  check("hit at 0 lives ends the game (phase 2)",
        g3.state[PHASE] === 2, `lives ${g3.state[LIVES]}`);
  check("game over emits SFX 4 and keeps BEST = max(score, best)",
        g3.state[SFX] === 4 && g3.state[BEST] === 12345,
        `sfx ${g3.state[SFX]}, best ${g3.state[BEST]}`);
  startPlay(g3); // phase 2 -> title (per MAIN: start goes to title)
  const viaTitle = g3.state[PHASE] === 0;
  if (viaTitle) startPlay(g3);
  check("restart reaches a fresh run (phase 1, 3 lives, score 0, BEST kept)",
        g3.state[PHASE] === 1 && g3.state[LIVES] === 3 &&
        g3.state[SCORE] === 0 && g3.state[BEST] === 12345,
        `via title: ${viaTitle}`);
}

// ============ stage / boss ============
{
  const g4 = makeGame(); startPlay(g4);
  g4.state[SKILLS] = 19;
  if (!enemies(g4).length) plantEnemy(g4, 0, 1, g4.state[PX], g4.state[PY], 900);
  shootDown(g4, enemies(g4)[0]);
  check("20th stage kill advances the stage and resets stage kills",
        g4.state[STAGE] === 2 && g4.state[SKILLS] === 0,
        `stage ${g4.state[STAGE]}, skills ${g4.state[SKILLS]}`);
  check("stage banner timer is set on advance (150)",
        g4.state[STAGET] === 150, `staget ${g4.state[STAGET]}`);
  g4.state[STAGE] = 2; g4.state[SKILLS] = 19;
  if (!enemies(g4).length) plantEnemy(g4, 0, 1, g4.state[PX], g4.state[PY], 900);
  shootDown(g4, enemies(g4)[0]);
  check("stage 3 is a boss stage (BOSSMAX 36, HP full)",
        g4.state[STAGE] === 3 && g4.state[BOSSMAX] === 36 &&
        g4.state[BOSSHP] === 36,
        `bossmax ${g4.state[BOSSMAX]}, bosshp ${g4.state[BOSSHP]}`);
  let xb = false;
  for (let i = 0; i < 900 && !xb; i++) {
    g4.step(1);
    if (activeSlots(g4, XB, 4, 10).length) xb = true;
  }
  check("boss fires enemy bullets", xb);
  for (let j = 0; j < 14; j++) g4.state[EB + j * 8] = 0;
  let spawnFrames = 0;
  for (let i = 0; i < 600; i++) {
    g4.step(1);
    spawnFrames += enemies(g4).length;
  }
  check("normal spawns stop while the boss is alive",
        spawnFrames === 0, `${spawnFrames} slot-frames in 600f`);
  const sc0 = g4.state[SCORE];
  g4.state[BOSSHP] = 1;
  g4.state[BOSSX] = g4.state[PX]; g4.state[BOSSY] = g4.state[PY];
  g4.state[BOSSZ] = 300;
  g4.setInput(BIT.FIRE);
  for (let i = 0; i < 300 && g4.state[BOSSMAX] !== 0; i++) g4.step(1);
  g4.setInput(0);
  check("boss kill: +1750 pts, stage advances, power-up drops",
        g4.state[BOSSMAX] === 0 && g4.state[SCORE] === sc0 + 1750 &&
        g4.state[STAGE] === 4 && g4.state[IACT] === 1,
        `score ${sc0} -> ${g4.state[SCORE]}, stage ${g4.state[STAGE]}, item ${g4.state[IACT]}`);
  // power-up pickup by steering
  for (let i = 0; i < 900 && g4.state[PUPT] === 0 && g4.state[IACT] !== 0; i++) {
    let b = 0;
    if (g4.state[PX] < g4.state[IX] - 100) b |= BIT.R;
    else if (g4.state[PX] > g4.state[IX] + 100) b |= BIT.L;
    if (g4.state[PY] < g4.state[IY] - 100) b |= BIT.U;
    else if (g4.state[PY] > g4.state[IY] + 100) b |= BIT.D;
    g4.setInput(b); g4.step(1);
  }
  g4.setInput(0);
  check("flying into the item grants the power-up timer",
        g4.state[PUPT] > 0, `pupt ${g4.state[PUPT]}`);
  for (let i = 0; i < 600 && bullets(g4).length; i++) g4.step(1);
  g4.setInput(BIT.FIRE); g4.step(1); g4.setInput(0);
  check("twin shot: one fire frame spawns exactly 2 bullets",
        bullets(g4).length === 2, `${bullets(g4).length} bullets`);
}

// ============ robustness ============
{
  const script = (t) => [0, 16, 17, 2, 8, 24, 4, 1, 16, 0][t % 10];
  const runScripted = () => {
    const gg = makeGame(424242); startPlay(gg);
    for (let t = 0; t < 600; t++) { gg.setInput(script(t)); gg.step(1); }
    return gg.state;
  };
  const s1 = runScripted(), s2 = runScripted();
  check("determinism: same seed + inputs -> identical state after 600f",
        JSON.stringify(s1) === JSON.stringify(s2));
}
{
  const g5 = makeGame(987654);
  startPlay(g5);
  let rngState = 12345;
  const rnd = () => (rngState = (rngState * 48271) % 2147483647);
  let wellFormed = true, soakErr = null;
  const t0 = process.hrtime.bigint();
  try {
    for (let t = 0; t < 3600; t++) {
      g5.setInput(rnd() % 64);
      const d = g5.step(1);
      if (t % 100 === 0 && !drawWellFormed(d)) wellFormed = false;
    }
  } catch (e) { soakErr = e; }
  const msPerFrame = Number(process.hrtime.bigint() - t0) / 1e6 / 3600;
  check("soak: 3600 random-input frames without a trap", soakErr === null,
        soakErr ? String(soakErr).slice(0, 80) : "no trap");
  check("soak: draw lists stay well-formed (sampled every 100f)", wellFormed);
  check("perf: average frame time < 8 ms", msPerFrame < 8,
        `${msPerFrame.toFixed(2)} ms/frame`);
}
{
  const g6 = makeGame(); startPlay(g6);
  g6.step(90);
  check("program frame counter tracks shim frames in play (90)",
        g6.state[FRAME] === 90, `frame ${g6.state[FRAME]}`);
  const sc0 = g6.state[SCROLL];
  g6.step(60);
  check("scroll advances during play", g6.state[SCROLL] > sc0,
        `${sc0} -> ${g6.state[SCROLL]}`);
}

console.log(`\nplaytest_harrier: ${nCheck - nFail}/${nCheck} PASS`);
process.exit(nFail ? 1 : 0);
