"""Build the NX-S showcase site (single NX-S program, in-language routing).

Routes: / (landing), /fact?n=, /fib?n=, /prime?n=, /sort?q=, /bench, /about.
All HTML is assembled inside the NX-S program (list + join); user input
is escaped (esc) and numbers go through the strict `num` parse.
Segments use symbolic labels (j@name / ?@name) resolved by this script.
"""
import re
from pathlib import Path

from nx import with_checksum
from nxstack import compile_nxs_package
from build_game import GAME_FUNCTIONS, game_segments, guess_segments

# The Harrier game source itself is NOT embedded in the page any
# more: the shim fetches it from the runtime worker (/harrier.nxs),
# which keeps this site's bundle small as the game grows.
HARRIER_HTML_1 = (
    "<div class='hero'><div class='logo' style='font-size:44px'>NX HARRIER</div>"
    "<p class='tag'>疑似3Dシューティング。ゲームロジックの全て（敵・弾・ボス・アイテム・ステージ進行）を "
    "NX-S プログラムが毎フレーム計算し、JSは描画と入力と音だけを担います。</p></div>"
    "<style>#cvwrap:fullscreen{display:flex;align-items:center;justify-content:center}"
    "#cvwrap:fullscreen canvas{width:100%;height:auto;max-height:100%}</style>"
    "<div id='cvwrap' style='background:rgb(11,6,32);border:1px solid rgb(30,41,59);"
    "border-radius:12px;overflow:hidden'>"
    "<canvas id='cv' width='960' height='540' style='width:100%;display:block;touch-action:none'></canvas></div>"
    "<div style='display:flex;gap:8px;margin:10px 0;flex-wrap:wrap'>"
    "<button id='bgmb' type='button'>BGM ON</button>"
    "<button id='fpsb' type='button'>60FPS</button>"
    "<button id='fsb' type='button'>FULLSCREEN</button></div>"
    "<p class='sub'>操作： 矢印キーで移動 / Space か Z でショット / Enter でスタート。"
    "スマホ・タブレットはドラッグで移動＋自動ショット、タップでスタート。"
    "20キルごとにステージが進み、3ステージごとにボス戦。アイテムを取ると15秒ツインショット。</p>"
)
HARRIER_SHIM = (
    "<script type='module'>"
    "import { runProgram } from 'https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs';"
    "let SRC = '';"
    "try { SRC = (await (await fetch('https://nxs-runtime.dp8d9s.workers.dev/harrier.nxs')).text()).trim(); } catch (e) { }"
    "const cv = document.getElementById('cv');"
    "const ctx = cv.getContext('2d');"
    "const PAL = ['#0b0620','#ffffff','#241243','#1a0533','#3d0a54','#12082e','#22d3ee','#ff2e88','#5b1049','#ff8c1a','#19f0ff','#7a4a21','#22c55e','#9ca3af','#facc15','#ef4444'];"
    "const ASSETS = { 1: 'https://nxs-runtime.dp8d9s.workers.dev/assets/boss.svg' };"
    "const IMGS = {};"
    "for (const id in ASSETS) { const im = new Image(); im.crossOrigin = 'anonymous'; im.onload = () => { IMGS[id] = im; }; im.src = ASSETS[id]; }"
    "function drawImg(id, x, y, w, h) { const im = IMGS[id]; if (im) { ctx.drawImage(im, x, y, w, h); return; } const cx = x + w / 2, cy = y + h / 2; ctx.fillStyle = PAL[15]; ctx.beginPath(); ctx.arc(cx, cy, w / 2, 0, 6.2832); ctx.fill(); ctx.fillStyle = PAL[7]; ctx.beginPath(); ctx.arc(cx, cy, w / 3, 0, 6.2832); ctx.fill(); ctx.fillStyle = PAL[9]; ctx.beginPath(); ctx.arc(cx, cy, w / 6, 0, 6.2832); ctx.fill(); }"
    "const state = new Array(320).fill(0);"
    "state[10] = (Date.now() % 2147483646) + 1;"
    "state[15] = parseInt(localStorage.getItem('nxharrier_best') || '0', 10) || 0;"
    "let keys = 0, touchBits = 0, frame = 0, best = state[15];"
    "const KEYMAP = { ArrowLeft: 1, ArrowRight: 2, ArrowUp: 4, ArrowDown: 8, Space: 16, KeyZ: 16, Enter: 32 };"
    "addEventListener('keydown', e => { ensureAudio(); const b = KEYMAP[e.code]; if (b) { keys |= b; e.preventDefault(); } });"
    "addEventListener('keyup', e => { const b = KEYMAP[e.code]; if (b) keys &= ~b; });"
    "function playerScreen() { const p = 218; return [480 + state[0] * p / 10000, 205 + 330 * p / 300 - state[1] * p / 10000]; }"
    "function touchPos(t) { const r = cv.getBoundingClientRect(); return [(t.clientX - r.left) * 960 / r.width, (t.clientY - r.top) * 540 / r.height]; }"
    "cv.addEventListener('touchstart', e => { e.preventDefault(); ensureAudio(); touchBits = 48; }, { passive: false });"
    "cv.addEventListener('touchmove', e => { e.preventDefault(); const pos = touchPos(e.changedTouches[0]); const ps = playerScreen(); let b = 16; if (pos[0] < ps[0] - 24) b |= 1; if (pos[0] > ps[0] + 24) b |= 2; if (pos[1] < ps[1] - 24) b |= 4; if (pos[1] > ps[1] + 24) b |= 8; touchBits = b; }, { passive: false });"
    "cv.addEventListener('touchend', e => { e.preventDefault(); touchBits = 0; }, { passive: false });"
    "const cap = (ns, act) => { if (ns === 7 && act === 20) return { __result: true, value: [state, keys | touchBits, frame], code: 0, confidence: 255, delta: {} }; throw new Error('cap'); };"
    "let AC = null, bgmOn = true, bgmTimer = null, bStep = 0;"
    "const BASS = [55, 0, 55, 55, 82.4, 0, 55, 55, 65.4, 0, 65.4, 65.4, 98, 0, 73.4, 0];"
    "const ARP = [220, 261.6, 329.6, 440, 523.3, 440, 329.6, 261.6];"
    "function tone(f, t, type, g) { if (!AC || !f) return; const o = AC.createOscillator(); const gn = AC.createGain(); o.type = type; o.frequency.value = f; gn.gain.setValueAtTime(g, AC.currentTime); gn.gain.exponentialRampToValueAtTime(0.001, AC.currentTime + t); o.connect(gn); gn.connect(AC.destination); o.start(); o.stop(AC.currentTime + t); }"
    "function ensureAudio() { if (AC) { if (AC.state === 'suspended') AC.resume(); return; } try { AC = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { } if (AC && !bgmTimer) bgmTimer = setInterval(bgmTick, 214); }"
    "function bgmTick() { if (!bgmOn || !AC) return; const s = bStep++; tone(BASS[s % 16], 0.2, 'sawtooth', 0.045); tone(ARP[s % 8], 0.11, 'square', 0.018); if (s % 32 === 0) tone(110, 0.5, 'triangle', 0.05); }"
    "function sfx(code) { if (!code) return; ensureAudio(); if (!AC) return; if (code === 1) tone(880, 0.08, 'square', 0.05); else if (code === 2) tone(160, 0.25, 'sawtooth', 0.12); else if (code === 3) tone(90, 0.4, 'sawtooth', 0.15); else if (code === 4) { tone(220, 0.7, 'triangle', 0.15); setTimeout(() => tone(110, 0.9, 'triangle', 0.15), 150); } else if (code === 5) { tone(660, 0.12, 'square', 0.08); setTimeout(() => tone(990, 0.18, 'square', 0.08), 90); } else if (code === 6) { tone(523.3, 0.14, 'square', 0.07); setTimeout(() => tone(659.3, 0.14, 'square', 0.07), 110); setTimeout(() => tone(784, 0.3, 'square', 0.07), 220); } }"
    "function render(d) { ctx.save(); if (state[16] > 0) ctx.translate((Math.random() * 10 - 5) | 0, (Math.random() * 10 - 5) | 0); let i = 0; while (i < d.length) { const op = d[i++]; if (op === 1) { ctx.fillStyle = PAL[d[i + 4]]; ctx.fillRect(d[i], d[i + 1], d[i + 2], d[i + 3]); i += 5; } else if (op === 2) { ctx.fillStyle = PAL[d[i + 3]]; ctx.beginPath(); ctx.arc(d[i], d[i + 1], d[i + 2], 0, 6.2832); ctx.fill(); i += 4; } else if (op === 3) { ctx.strokeStyle = PAL[d[i + 4]]; ctx.lineWidth = d[i + 5]; ctx.beginPath(); ctx.moveTo(d[i], d[i + 1]); ctx.lineTo(d[i + 2], d[i + 3]); ctx.stroke(); i += 6; } else if (op === 4) { ctx.fillStyle = PAL[d[i + 4]]; ctx.font = 'bold ' + d[i + 3] + 'px monospace'; ctx.fillText(String.fromCharCode(d[i]), d[i + 1], d[i + 2] + d[i + 3]); i += 5; } else if (op === 5) { drawImg(d[i], d[i + 1], d[i + 2], d[i + 3], d[i + 4]); i += 5; } else break; } ctx.restore(); }"
    "const bgmb = document.getElementById('bgmb');"
    "bgmb.onclick = () => { bgmOn = !bgmOn; bgmb.textContent = bgmOn ? 'BGM ON' : 'BGM OFF'; ensureAudio(); };"
    "let fps60 = true;"
    "const fpsb = document.getElementById('fpsb');"
    "fpsb.onclick = () => { fps60 = !fps60; fpsb.textContent = fps60 ? '60FPS' : '30FPS'; };"
    "document.getElementById('fsb').onclick = () => { const el = document.getElementById('cvwrap'); if (document.fullscreenElement) document.exitFullscreen(); else if (el.requestFullscreen) el.requestFullscreen(); };"
    "if ('serviceWorker' in navigator) { try { navigator.serviceWorker.register('/sw.js'); } catch (e) { } }"
    "let lastDraw = [], last = 0, acc = 0, flip = false;"
    "function logicStep() { frame++; if (!SRC) { lastDraw = []; return; } let draw = []; try { draw = runProgram(SRC, { cap, maxSteps: 200000 }); } catch (e) { draw = []; } lastDraw = draw; sfx(state[12]); if (state[15] > best) { best = state[15]; try { localStorage.setItem('nxharrier_best', String(best)); } catch (e) { } } }"
    "function loop(ts) { requestAnimationFrame(loop); if (!last) last = ts; let dt = ts - last; last = ts; if (dt > 250) dt = 250; acc += dt; let stepped = false; while (acc >= 16.7) { acc -= 16.7; logicStep(); stepped = true; } if (stepped) { flip = !flip; if (fps60 || flip) render(lastDraw); } }"
    "requestAnimationFrame(loop);"
    "</script>"
)
assert '"' not in HARRIER_SHIM and "\\" not in HARRIER_SHIM

# Round 23: the /play playground. Like /harrier, the page is a thin
# shim over the runtime worker's runtime.mjs; the examples avoid
# literal double quotes (built via String.fromCharCode(34)) so the
# shim obeys the same no-quote / no-backslash literal rule.
PLAY_HTML = (
    "<div class='hero'><div class='logo' style='font-size:44px'>PLAYGROUND</div>"
    "<p class='tag'>ブラウザの中で NX-S を書いて、その場で実行できます。"
    "ランタイムは NX HARRIER と同じもの（nxs-runtime の runtime.mjs）を読み込みます。</p></div>"
    "<div class='card'><p><b>例題</b>（クリックで読み込み）</p>"
    "<div id='exbtns' style='display:flex;gap:8px;flex-wrap:wrap;margin:8px 0'></div>"
    "<textarea id='src' rows='6' style='width:100%;background:rgb(2,6,23);"
    "border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;"
    "padding:10px 12px;font:inherit' spellcheck='false'></textarea>"
    "<div style='margin:10px 0'><button id='run' type='button'>実行</button></div>"
    "<pre id='out' style='background:rgb(2,6,23);border:1px solid rgb(30,41,59);"
    "border-radius:8px;padding:12px;min-height:44px;white-space:pre-wrap'></pre>"
    "<p class='sub'>チェックサム（末尾の #xx）は無ければ自動で付けます。"
    "ステップ上限は 200,000。結果がリスト／マップのときは構造を表示します。"
    "エラーは TRAP として表示されます。</p></div>"
)
PLAY_SHIM = (
    "<script type='module'>"
    "import { runProgram, TextVal } from 'https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs';"
    "const Q = String.fromCharCode(34);"
    "const EX = ["
    "['計算', 's1 7 5 + 3 * ret'],"
    "['階乗（再帰）', 's1 5 cl1.1 ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret'],"
    "['テキスト連結', 's1 ' + Q + 'Hello, ' + Q + ' ' + Q + 'NX-S!' + Q + ' cat ret'],"
    "['リスト集計', 's1 lst 1 psh 2 psh 3 psh 4 psh sum ret'],"
    "['マップ集計', 's1 map 10 s' + Q + 'a' + Q + ' 20 s' + Q + 'b' + Q + ' mvals sum ret'],"
    "['ソート', 's1 lst 3 psh 1 psh 2 psh sort ret']"
    "];"
    "const ta = document.getElementById('src');"
    "const out = document.getElementById('out');"
    "const box = document.getElementById('exbtns');"
    "for (const pair of EX) { const b = document.createElement('button'); b.type = 'button'; b.textContent = pair[0]; b.onclick = () => { ta.value = pair[1]; }; box.appendChild(b); }"
    "ta.value = EX[0][1];"
    "const B36 = '0123456789abcdefghijklmnopqrstuvwxyz';"
    "function withChk(body) { if (body.indexOf('#') >= 0) return body; let s = 0; const bs = new TextEncoder().encode(body); for (const b of bs) s += b; const v = s % 1296; return body + '#' + B36[Math.floor(v / 36)] + B36[v % 36]; }"
    "function show(v) { if (v instanceof TextVal) return v.s; if (Array.isArray(v)) return '[' + v.map(show).join(', ') + ']'; if (v instanceof Map) { const ps = []; for (const e of v) ps.push(show(e[0]) + ': ' + show(e[1])); return '{' + ps.join(', ') + '}'; } return String(v); }"
    "document.getElementById('run').onclick = () => { const src = ta.value.trim(); if (!src) { out.textContent = '（ソースが空です）'; return; } try { const r = runProgram(withChk(src), { maxSteps: 200000 }); out.textContent = '=> ' + show(r); } catch (e) { out.textContent = 'TRAP: ' + e.message; } };"
    "</script>"
)
assert '"' not in PLAY_SHIM and "\\" not in PLAY_SHIM

HERE = Path(__file__).resolve().parent
REG = HERE.parent / "spec" / "chax_web_registry.json"

CSS = (
    "<style>*{margin:0;box-sizing:border-box}"
    "body{background:rgb(9,11,17);color:rgb(226,232,240);"
    "font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}"
    "a{color:rgb(103,232,249);text-decoration:none}"
    "a:hover{text-decoration:underline}"
    ".wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}"
    "nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;"
    "border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}"
    "nav b{color:rgb(226,232,240)}"
    ".hero{padding:52px 0 20px}"
    ".logo{font-size:68px;font-weight:800;letter-spacing:-2px;"
    "background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));"
    "-webkit-background-clip:text;background-clip:text;color:transparent}"
    ".tag{font-size:19px;color:rgb(148,163,184)}"
    ".card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);"
    "border-radius:14px;padding:22px;margin:16px 0}"
    ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}"
    ".num{font-size:29px;font-weight:700;color:rgb(103,232,249)}"
    ".sub{color:rgb(148,163,184);font-size:14px}"
    "input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);"
    "color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}"
    "button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;"
    "border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}"
    "code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}"
    "footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;"
    "border-top:1px solid rgb(30,41,59);padding-top:18px}"
    "h2{margin:24px 0 8px}p{margin:8px 0}"
    ".board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}"
    ".cell{display:flex;align-items:center;justify-content:center;height:92px;"
    "font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);"
    "border-radius:12px;color:rgb(226,232,240)}"
    "a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}"
    ".cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style>"
)
HEAD = (
    "<!doctype html><html lang='ja'><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>NX-S — AIが書くための言語</title>"
    "<meta property='og:title' content='NX-S — AI専用言語'>"
    "<meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'>"
    "<meta property='og:type' content='website'>"
    "<meta name='twitter:card' content='summary'>"
    "<meta name='theme-color' content='#0b0620'>"
    "<link rel='manifest' href='/manifest.webmanifest'>"
    "<link rel='icon' href='/icon.svg'>"
    + CSS + "</head><body><div class='wrap'>"
)
NAV = (
    "<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/play'>プレイグラウンド</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a>"
    "<a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a>"
    "<a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>"
)
FOOT = (
    "<footer>このページはNX-Sプログラムが生成しています。"
    "Powered by NX-S / CHA-X。</footer></div></body></html>"
)


def page(chunks):
    """Items that assemble a page (list of chunks) into r3.

    A chunk is one item (usually a literal or a register load), or a
    list of items whose net effect leaves exactly one value on the
    stack (e.g. ["<6", "str", "txt"]).
    """
    items = ["lst"]
    for c in chunks:
        if isinstance(c, list):
            items += c
        else:
            items.append(c)
        items.append("psh")
    items += ['""', "join", ">3"]
    return items


SEGMENTS = [
    ("start", [
        "7", "1", "cap0", "val", ">0",
        "<0", '"path"', "mget", ">1",
        "<1", '"/"', "xeq", "?@home",
        "<1", '"/game"', "xeq", "?@g_start",
        "<1", '"/guess"', "xeq", "?@u_start",
        "<1", '"/omikuji"', "xeq", "?@omikuji",
        "<1", '"/harrier"', "xeq", "?@harrier",
        "<1", '"/play"', "xeq", "?@play",
        "<1", '"/fact"', "xeq", "?@fact",
        "<1", '"/fib"', "xeq", "?@fib",
        "<1", '"/prime"', "xeq", "?@prime",
        "<1", '"/sort"', "xeq", "?@sort",
        "<1", '"/bench"', "xeq", "?@bench",
        "<1", '"/about"', "xeq", "?@about",
        "404", ">4",
    ] + page([f'"{HEAD}"', f'"{NAV}"',
              '"<h2>404 — ページがありません</h2><p><a href=\'/\'>Homeへ戻る</a></p>"',
              f'"{FOOT}"']) + [
        "j@end",
    ]),
    # ---- home ----
    ("home", [
        "200", ">4",
        "<0", '"query"', "mget", ">1",
        "<1", '"name"', "has", "?@named",
        '"ゲスト"', ">2",
        "j@gotname",
    ]),
    ("named", [
        "<1", '"name"', "mget", ">2",
    ]),
    ("gotname", [
        "<2", "esc", ">2",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<div class=\'hero\'><div class=\'logo\'>NX-S</div>"',
        '"<p class=\'tag\'>AIが書くためだけに設計された、実行できる言語。</p></div>"',
        '"<div class=\'card\'><p>ようこそ、"',
        "<2", '" さん。</p><p class=\'sub\'>このサイトはNX-Sのプログラムが'
        'サーバー側で組み立てています。HTMLも、計算も、ルーティングも全部NX-Sです。</p></div>"',
        '"<p><a href=\'https://github.com/dp8d9s-cloud/nx-s\'><b>GitHub リポジトリ</b></a>'
        ' — ソースコード・仕様書・テストを公開しています。</p>"',
        '"<div class=\'grid\'>"',
        '"<div class=\'card\'><div class=\'num\'>606</div><p>生成トークン（16課題）</p>'
        '<p class=\'sub\'>Bloodは1,152 — 約半分で同じ課題を全正解</p></div>"',
        '"<div class=\'card\'><div class=\'num\'>5.4 ns</div><p>1命令あたり（C変換）</p>'
        '<p class=\'sub\'>ネイティブのBlood（6.0 ns）を逆転 — インタプリタの壁を越えた</p></div>"',
        '"<div class=\'card\'><div class=\'num\'>16 KB</div><p>配布バイナリ</p>'
        '<p class=\'sub\'>Bloodは127 KB — 約7.8倍軽い</p></div>"',
        '"<div class=\'card\'><div class=\'num\'>9勝0敗</div><p>対Blood全面対決（互角2）</p>'
        '<p class=\'sub\'>テキスト生成でも 3.17 vs 3.47 µs/rep で逆転（保全ハーネス実測） — 全軸で負けなし</p></div>"',
        '"</div>"',
        '"<h2>遊んでみる</h2><div class=\'grid\'>"',
        '"<div class=\'card\'><p><b>階乗</b></p><form action=\'/fact\' method=\'get\'>'
        '<input name=\'n\' type=\'number\' min=\'0\' max=\'20\' value=\'5\'> '
        '<button>計算</button></form></div>"',
        '"<div class=\'card\'><p><b>フィボナッチ</b></p><form action=\'/fib\' method=\'get\'>'
        '<input name=\'n\' type=\'number\' min=\'1\' max=\'90\' value=\'10\'> '
        '<button>計算</button></form></div>"',
        '"<div class=\'card\'><p><b>素数判定</b></p><form action=\'/prime\' method=\'get\'>'
        '<input name=\'n\' type=\'number\' min=\'2\' max=\'1000000\' value=\'97\'> '
        '<button>判定</button></form></div>"',
        '"<div class=\'card\'><p><b>NX HARRIER</b></p><p>疑似3Dシューティング。ゲームロジック全部を NX-S で書き、'
        'ブラウザで毎フレーム実行しています。</p>'
        '<p><a href=\'/harrier\'>出撃する</a></p></div>"',
        '"<div class=\'card\'><p><b>NX BUSTER</b></p><p>ロックマンX風2Dアクション。ダッシュ、壁キック、'
        'チャージショットまで、ゲームロジック全部を NX-S で書いています。</p>'
        '<p><a href=\'https://nxs-runtime.dp8d9s.workers.dev/buster\'>出撃する</a></p></div>"',
        '"<div class=\'card\'><p><b>一言アプリ自動販売機</b></p><p>割り勘・検算できる抽選・単位変換など、'
        '日常の小物アプリを全部 NX-S で書いて並べた店。新しい小物は店主への声かけで増えます。</p>'
        '<p><a href=\'https://nxs-apps.dp8d9s.workers.dev/\'>店をのぞく</a></p></div>"',
        '"<div class=\'card\'><p><b>三目並べ</b></p><p>CPU と対戦。盤面は3進数の数字ひとつで URL に載っています。</p>'
        '<p><a href=\'/game\'>対戦する</a></p></div>"',
        '"<div class=\'card\'><p><b>数当てゲーム</b></p><p>部屋番号ごとに決まる 1〜100 の数を当てるゲーム。</p>'
        '<p><a href=\'/guess\'>遊ぶ</a></p></div>"',
        '"</div>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- omikuji (HOST_RANDOM capability) ----
    ("omikuji", [
        "200", ">4",
        "7", "2", "cap0", "val", "5", "mod", ">5",
        "<5", "0", "eq", "?@omi0",
        "<5", "1", "eq", "?@omi1",
        "<5", "2", "eq", "?@omi2",
        "<5", "3", "eq", "?@omi3",
        '"凶"', ">6",
        "j@omi_show",
    ]),
    ("omi0", ['"大吉"', ">6", "j@omi_show"]),
    ("omi1", ['"吉"', ">6", "j@omi_show"]),
    ("omi2", ['"中吉"', ">6", "j@omi_show"]),
    ("omi3", ['"小吉"', ">6", "j@omi_show"]),
    ("omi_show", page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>おみくじ</h2><div class=\'card\'><div class=\'num\'>"',
        "<6",
        '"</div><p>NX-S の乱数 capability（HOST_RANDOM）で引いています。'
        '開くたびに結果が変わります。</p>'
        '<p><a href=\'/omikuji\'>もう一度引く</a> ／ '
        '<a href=\'/\'>Homeへ戻る</a></p></div>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- factorial ----
    ("fact", [
        "200", ">4",
        "<0", '"query"', "mget", ">1",
        "<1", '"n"', "has", "?@fact_n",
        "5", ">5",
        "j@fact_chk",
    ]),
    ("fact_n", [
        "<1", '"n"', "mget", "num", ">5",
    ]),
    ("fact_chk", [
        "<5", "20", "swp", "lt", "?@fact_big",  # 20 < n -> too big
        "<5", "cl1.1", ">6",
        # expansion list: n, n-1, ..., 1 (or just 1 when n == 0)
        "lst", ">7",
        "<5", "0", "eq", "?@fact_one",
        "<5", ">8",
        "j@fact_loop",
    ]),
    ("fact_one", [
        "1", ">8",
    ]),
    ("fact_loop", [
        "<8", "0", "eq", "?@fact_done",
        "<7", "<8", "psh", ">7",
        "<8", "1", "-", ">8",
        "j@fact_loop",
    ]),
    ("fact_done", [
        "<7", '" × "', "join", ">7",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>階乗</h2><div class=\'card\'><p class=\'num\'>"',
        "<7",
        '" = "',
        ["<6", "str", "txt"],
        '"</p><p class=\'sub\'>"',
        ["<5", "str", "txt"],
        '"! を再帰関数で計算しました。</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    ("fact_big", [
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>階乗</h2><div class=\'card\'><p>n は 20 までです'
        '（21! は64bit整数に収まりません）。</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- fibonacci ----
    ("fib", [
        "200", ">4",
        "<0", '"query"', "mget", ">1",
        "<1", '"n"', "has", "?@fib_n",
        "10", ">5",
        "j@fib_chk",
    ]),
    ("fib_n", [
        "<1", '"n"', "mget", "num", ">5",
    ]),
    ("fib_chk", [
        "<5", "90", "swp", "lt", "?@fib_big",
        "<5", "0", "eq", "?@fib_big",
        "lst", ">7",
        "0", ">8",          # a
        "1", ">9",          # b
        "0", ">10",         # i
    ]),
    ("fib_loop", [
        "<10", "<5", "lt", "?@fib_body",
        "j@fib_done",
    ]),
    ("fib_body", [
        "<7", "<8", "psh", ">7",
        "<8", "<9", "+", "<9", ">8", ">9",
        "<10", "1", "+", ">10",
        "j@fib_loop",
    ]),
    ("fib_done", [
        "<7", '", "', "join", ">7",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>フィボナッチ数列</h2><div class=\'card\'><p>F(0) から F("',
        ["<5", "str", "txt"],
        '"-1) まで：</p><p class=\'num\' style=\'font-size:19px\'>"',
        "<7",
        '"</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    ("fib_big", [
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>フィボナッチ</h2><div class=\'card\'><p>n は 1 から 90 の間でお願いします。</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- prime ----
    ("prime", [
        "200", ">4",
        "<0", '"query"', "mget", ">1",
        "<1", '"n"', "has", "?@prime_n",
        "97", ">5",
        "j@prime_chk",
    ]),
    ("prime_n", [
        "<1", '"n"', "mget", "num", ">5",
    ]),
    ("prime_chk", [
        "<5", "2", "lt", "?@prime_bad",              # n < 2 -> bad
        "1000000", "<5", "lt", "?@prime_bad",        # 1e6 < n -> bad
        "2", ">8",          # d
        "0", ">9",          # found divisor (0 = none)
    ]),
    ("prime_loop", [
        "<8", "<8", "*", "<5", "swp", "lt", "?@prime_done",  # n < d*d -> done
        "<5", "dup", "<8", "/", "<8", "*", "-", "0", "eq", "?@prime_div",
        "<8", "1", "+", ">8",
        "j@prime_loop",
    ]),
    ("prime_div", [
        "<8", ">9",
        "j@prime_done",
    ]),
    ("prime_done", [
        "<9", "0", "eq", "?@prime_yes",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>素数判定</h2><div class=\'card\'><p class=\'num\'>"',
        ["<5", "str", "txt"],
        '" = "',
        ["<9", "str", "txt"],
        '" × "',
        ["<5", "<9", "/", "str", "txt"],
        '"</p><p>素数ではありません。</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    ("prime_yes", [
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>素数判定</h2><div class=\'card\'><p class=\'num\'>"',
        ["<5", "str", "txt"],
        '"</p><p>素数です。</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    ("prime_bad", [
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>素数判定</h2><div class=\'card\'><p>n は 2 以上 1,000,000 以下でお願いします。</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- sort (split -> num -> sort -> join, R6) ----
    ("sort", [
        "200", ">4",
        "<0", '"query"', "mget", ">1",
        "<1", '"q"', "has", "?@sort_q",
        '"5 2 9 1 7"', ">5",
        "j@sort_go",
    ]),
    ("sort_q", [
        "<1", '"q"', "mget", ">5",
    ]),
    ("sort_go", [
        "<5", "esc", ">2",
        "<5", '" "', "split", ">6",
        "lst", ">7",
        "0", ">8",
    ]),
    ("sort_cv", [
        "<8", "<6", "len", "lt", "?@sort_cv_body",
        "j@sort_sorted",
    ]),
    ("sort_cv_body", [
        "<7", "<6", "<8", "get", "num", "psh", ">7",
        "<8", "1", "+", ">8",
        "j@sort_cv",
    ]),
    ("sort_sorted", [
        "<7", "sort", ">7",
        "lst", ">9",
        "0", ">8",
    ]),
    ("sort_tx", [
        "<8", "<7", "len", "lt", "?@sort_tx_body",
        "j@sort_show",
    ]),
    ("sort_tx_body", [
        "<9", "<7", "<8", "get", "str", "txt", "psh", ">9",
        "<8", "1", "+", ">8",
        "j@sort_tx",
    ]),
    ("sort_show", [
        "<9", '" "', "join", ">6",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>ソート</h2><div class=\'card\'><p>入力： "',
        "<2",
        '"</p><p class=\'num\' style=\'font-size:19px\'>"',
        "<6",
        '"</p><p class=\'sub\'>スペース区切りの整数を split → num → sort → join で並べ替えました。</p></div>"',
        '"<div class=\'card\'><form action=\'/sort\' method=\'get\'>'
        '<input name=\'q\' value=\'5 2 9 1 7\' style=\'width:260px\'> '
        '<button>並べ替える</button></form></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- bench ----
    ("bench", [
        "200", ">4",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>ベンチマーク — Blood との直接対決</h2>"',
        '"<div class=\'card\'><p><b>AI生成（同一モデル・同一8課題×2）</b></p>'
        '<p>成功率：全形式 16/16</p>'
        '<p>生成トークン：NX-S <span class=\'num\'>606</span> / Python 622 / Blood 1,152</p></div>"',
        '"<div class=\'card\'><p><b>実行速度（剰余ループ・ns/命令）</b></p>'
        '<p>NX-S（C変換）<span class=\'num\'>5.4</span> / Blood（ネイティブ）6.03 / NX-S（JS）296 / NX-S（Python VM）10,731</p></div>"',
        '"<div class=\'card\'><p><b>テキスト生成（30,000文字の構築・µs/rep）</b></p>'
        '<p>NX-S（C変換）<span class=\'num\'>3.17</span> / Blood 3.47 µs/rep — 保全ハーネス（bench_text）で再測定し、ビルダーのセグメントキャッシュで逆転</p></div>"',
        '"<div class=\'card\'><p><b>float（sqrt 20万回の合計・ms）</b></p>'
        '<p>NX-S 0.85〜0.90 / Blood 0.83 — 互角（保全ハーネス実測・誤差帯域で入れ替わる）</p></div>"',
        '"<div class=\'card\'><p><b>全面対決スコア</b></p>'
        '<p>勝ち9（生成トークン／整数／テキスト／サイズ／ビルド／正規表現／例外／権限境界）・互角2（float／JSON）・負け0</p></div>"',
        '"<div class=\'card\'><p><b>配布とビルド</b></p>'
        '<p>バイナリ：NX-S 16 KB / Blood 127 KB</p><p>ビルド時間：NX-S 0.08秒 / Blood 2.6秒</p></div>"',
        '"<div class=\'card\'><p><b>トークン効率（同一プログラム）</b></p>'
        '<p>NX-S は Python 比 −18%、旧NX比 −43%（cl100k／Qwen両トークナイザで同順位）</p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    # ---- about ----
    ("about", [
        "200", ">4",
    ] + page([
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>About NX-S</h2>"',
        '"<div class=\'card\'><p>NX-S は、ちゃ（dots）が2026年9月に作った AI/Executor 向け言語 '
        'CHA-X/PL を土台に、人間の可読性を捨てて AI の生成に全振りした新しい生成面です。</p></div>"',
        '"<div class=\'card\'><p><b>設計の柱</b></p>'
        '<p>・書き方は1通りだけ（canonical）— 迷う余地を文法から消す</p>'
        '<p>・スタック式でトークンを最小化 — レジスタ番地を書かない</p>'
        '<p>・チェックサム付き — 壊れた生成は実行前に落ちる</p>'
        '<p>・権限は capability 境界で fail-closed — 許可された操作しか呼べない</p>'
        '<p>・TEXT型で文字列を隔離 — 入力はエスケープなしにHTMLへ混ざらない</p></div>"',
        '"<div class=\'card\'><p><b>実行の道は3つ</b></p>'
        '<p>参照VM（Python）／ JSランタイム（このサイト）／ C変換（ネイティブ）。'
        '同じプログラムが全部で動きます。C変換は型付きコード生成・エスケープ解析・'
        'ロープ構造ビルダーで、テキスト生成でもネイティブ言語を上回ります。</p></div>"',
        '"<div class=\'card\'><p><b>ソースコード（GitHub）</b></p>'
        '<p>仕様書・実装・テスト一式を公開しています：'
        '<a href=\'https://github.com/dp8d9s-cloud/nx-s\'>github.com/dp8d9s-cloud/nx-s</a></p></div>"',
        '"<p><a href=\'/\'>Homeへ戻る</a></p>"',
        f'"{FOOT}"',
    ]) + [
        "j@end",
    ]),
    ("harrier", [
        "200", ">4",
    ] + page([f'"{HEAD}"', f'"{NAV}"', f'"{HARRIER_HTML_1}"',
              f'"{HARRIER_SHIM}"', f'"{FOOT}"']) + [
        "j@end",
    ]),
    ("play", [
        "200", ">4",
    ] + page([f'"{HEAD}"', f'"{NAV}"', f'"{PLAY_HTML}"',
              f'"{PLAY_SHIM}"', f'"{FOOT}"']) + [
        "j@end",
    ]),
    ("end", [
        "map", '"status"', "<4", "set", '"body"', "<3", "set", "ret",
    ]),
    ("fn1", [
        "fn1.1",
        "dup", "2", "lt", "?10",
        "dup", "1", "-", "cl1.1", "*", "j10",
        ">2", "<2", "ret",
    ]),
]

# Game segments go into main flow just before the shared "end" segment;
# game functions are appended after fn1 (function sections trail main).
_end_idx = next(i for i, (name, _) in enumerate(SEGMENTS) if name == "end")
SEGMENTS[_end_idx:_end_idx] = (game_segments(page, HEAD, NAV, FOOT)
                               + guess_segments(page, HEAD, NAV, FOOT))
SEGMENTS += GAME_FUNCTIONS


def build() -> str:
    labels: dict[str, int] = {}
    items: list[str] = []
    for name, segment in SEGMENTS:
        labels[name] = len(items)
        items.extend(segment)
    resolved = []
    for item in items:
        m = re.fullmatch(r"([j?])@(\w+)", item)
        if m:
            resolved.append(f"{m.group(1)}{labels[m.group(2)]}")
        else:
            resolved.append(item)
    return "s1 " + " ".join(resolved)


if __name__ == "__main__":
    source = with_checksum(build())
    (HERE / "site.nxs").write_text(source + "\n", encoding="utf-8")
    package = compile_nxs_package(source, registry_path=REG)
    (HERE / "site.cxp1").write_bytes(package)
    print(f"source: {len(source)} chars, package: {len(package)} bytes")
