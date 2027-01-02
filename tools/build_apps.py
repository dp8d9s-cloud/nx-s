#!/usr/bin/env python3
"""Build the "hitokoto app vending machine" (nxs-apps).

Every app in the catalog is a standalone NX-S program. The web host
(the apps_worker.mjs shim) only does I/O: it renders the catalog and
the order board (KV), shows each app's form, feeds the field values
to the program through HOST_APP_INPUT (ns 7, act 30) and displays
whatever the program leaves on the stack top:

  TEXT        -> shown as-is
  int         -> shown as a number
  list of TEXT -> one element per line

App contract (v1, fixed):
  * cap (7,30) HOST_APP_INPUT, args 0 -> the input values as a list,
    in field-definition order. Number fields arrive as int (apps that
    need decimals take TEXT and parse it themselves); text fields
    arrive as TEXT.
  * cap (7,2) HOST_RANDOM -> one u32 from the host's crypto RNG.
  * The program ends with the result on the stack top (`ret`).

Outputs:
  tools/apps/<id>.nxs    assembled source with checksum
  tools/apps/<id>.cxp1   compiled package (registry-checked build)
  tools/apps/apps.json   metadata + sources (used by the tests)
  tools/apps_worker.mjs  the generated Cloudflare Worker bundle
"""
import json
from pathlib import Path

from nx import with_checksum
from nxasm import assemble
from nxstack import compile_nxs_package

HERE = Path(__file__).resolve().parent
REG = HERE.parent / "spec" / "chax_web_registry.json"
OUT = HERE / "apps"

INPUT = "7 30 cap0 val >0"

APPS = [
    {
        "id": "warikan",
        "title": "割り勘計算",
        "desc": "合計金額と人数から、1人あたり（端数切り上げ）・集める総額・余りを計算します。",
        "fields": [
            {"key": "total", "label": "合計金額（円）", "type": "int", "def": "10000"},
            {"key": "people", "label": "人数", "type": "int", "def": "3"},
        ],
        "src": f"""
{INPUT}
<0 0 get >1
<0 1 get >2
<2 1 lt ?@bad
<1 0 lt ?@bad
<1 <2 + 1 - <2 / >3
<3 <2 * >4
<4 <1 - >5
lst "1人あたり " <3 str txt cat " 円" cat psh
"集める総額 " <4 str txt cat " 円" cat psh
"余り " <5 str txt cat " 円" cat psh
ret
@bad
lst "金額は0以上、人数は1以上で入力してください" psh ret
""",
    },
    {
        "id": "lottery",
        "title": "検算できる抽選",
        "desc": "参加者とシードから当選者を決めます。乱数は使わず、シードで決まる決定的アルゴリズム（Park-Miller）なので、同じ参加者とシードを入れれば誰でも同じ結果を再現して検算できます。",
        "fields": [
            {"key": "names", "label": "参加者（カンマまたは空白区切り）", "type": "text",
             "def": "たろう,はなこ,じろう,さくら,けん"},
            {"key": "seed", "label": "シード（整数）", "type": "int", "def": "42"},
        ],
        "src": f"""
use:prng
{INPUT}
<0 0 get >1
<0 1 get >2
<1 "," split >3
lst >4
0 >5
@loop <5 <3 len lt ?@body j@done
@body <3 <5 get >6
<6 " " split >7
0 >8
@iloop <8 <7 len lt ?@ibody j@idone
@ibody <7 <8 get >9
<9 tlen 0 ne ?@add j@inext
@add <4 <9 psh >4
@inext <8 1 + >8 j@iloop
@idone <5 1 + >5 j@loop
@done <4 len >10
<10 0 eq ?@nonames
<2 2147483646 mod >11
<11 0 lt ?@neg j@pos
@neg <11 2147483646 + >11
@pos <11 1 + >11
<11 cl@prng.1 >11
<11 cl@prng.1 >11
<11 cl@prng.1 >11
<11 <10 mod >12
lst "当選者: " <4 <12 get cat psh
"参加者数: " <10 str txt cat psh
"シード: " <2 str txt cat psh
"同じ参加者とシードで、必ず同じ結果になります" psh
ret
@nonames
lst "参加者が空です" psh ret
""",
    },
    {
        "id": "password",
        "title": "パスワード生成",
        "desc": "ホストの暗号論的乱数（HOST_RANDOM）からパスワードを作ります。使い捨て用途向けです。本格的なパスワード管理には専用ツールを使ってください。",
        "fields": [
            {"key": "length", "label": "文字数（1〜128）", "type": "int", "def": "16"},
            {"key": "symbols", "label": "記号", "type": "select",
             "options": [[0, "なし"], [1, "あり"]]},
        ],
        "src": f"""
{INPUT}
<0 0 get >1
<0 1 get >2
<1 1 lt ?@bad
<1 129 lt ?@ok
@bad
"文字数は1から128の間で指定してください" ret
@ok
"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" >3
<2 0 ne ?@sym j@nosym
@sym <3 "!$%&*+-=?@^_~" cat >3
@nosym
"" >4
0 >5
@loop <5 <1 lt ?@body j@done
@body 7 2 cap0 val <3 tlen mod >6
<3 <6 <6 1 + tslice <4 swp cat >4
<5 1 + >5 j@loop
@done <4 ret
""",
    },
    {
        "id": "convert",
        "title": "単位変換",
        "desc": "km⇔mile、kg⇔lb、℃⇔℉ の6種の変換を float 計算します。値は小数でも大丈夫です（15桁まで）。",
        "fields": [
            {"key": "value", "label": "値（小数可）", "type": "text", "def": "10.5"},
            {"key": "code", "label": "変換", "type": "select",
             "options": [[1, "km → mile"], [2, "mile → km"], [3, "kg → lb"],
                         [4, "lb → kg"], [5, "℃ → ℉"], [6, "℉ → ℃"]]},
        ],
        "src": f"""
{INPUT}
<0 0 get >1
<0 1 get >2
<1 >15
<1 tlen >3
<3 0 eq ?@bad
<1 0 1 tslice >4
1 >5
0 >6
<4 "-" xeq ?@neg j@parse
@neg -1 >5
1 >6
@parse
<1 <6 <3 tslice >1
<1 "." split >7
<7 len >8
<8 1 eq ?@one
<8 2 eq ?@two
j@bad
@one
<7 0 get >9
"" >10
j@p2
@two
<7 0 get >9
<7 1 get >10
@p2
<9 tlen 0 eq ?@iz j@inz
@iz 0 >11
j@frac
@inz <9 num >11
@frac
<10 tlen >12
<12 0 eq ?@fz j@fnz
@fz <11 i2f >11
j@val
@fnz 1 >13
0 >14
@pow10 <14 <12 lt ?@pb j@pd
@pb <13 10 * >13
<14 1 + >14 j@pow10
@pd <11 i2f <10 num i2f <13 i2f f/ f+ >11
@val
<5 i2f <11 f* >11
<2 1 eq ?@c1
<2 2 eq ?@c2
<2 3 eq ?@c3
<2 4 eq ?@c4
<2 5 eq ?@c5
<2 6 eq ?@c6
j@bad
@c1 <11 0.621371 f* >12 "km" >13 "mile" >14 j@out
@c2 <11 1.609344 f* >12 "mile" >13 "km" >14 j@out
@c3 <11 2.204623 f* >12 "kg" >13 "lb" >14 j@out
@c4 <11 0.453592 f* >12 "lb" >13 "kg" >14 j@out
@c5 <11 1.8 f* 32 i2f f+ >12 "℃" >13 "℉" >14 j@out
@c6 <11 32 i2f f- 1.8 f/ >12 "℉" >13 "℃" >14 j@out
@out
<15 " " cat <13 cat " = " cat <12 fstr cat " " cat <14 cat ret
@bad
"値と変換の種類を確認してください" ret
""",
    },
    {
        "id": "days",
        "title": "日数計算",
        "desc": "2つの日付（yyyymmdd）の日数差を計算します。通日への変換は NX-S の整数演算だけで実装しています（civil date アルゴリズム）。",
        "fields": [
            {"key": "d1", "label": "第1の日付（yyyymmdd）", "type": "int", "def": "20270101"},
            {"key": "d2", "label": "第2の日付（yyyymmdd）", "type": "int", "def": "20280101"},
        ],
        "src": f"""
use:abs
{INPUT}
<0 0 get >1
<0 1 get >2
<1 cl2.1 0 eq ?@bad
<2 cl2.1 0 eq ?@bad
<1 cl1.1 >3
<2 cl1.1 >4
<4 <3 - >5
<5 0 lt ?@neg "" >6 j@sgn
@neg "-" >6
@sgn
lst "日数差（第2 − 第1）: " <6 cat <5 cl@abs.1 str txt cat " 日" cat psh
"絶対値: " <5 cl@abs.1 str txt cat " 日" cat psh
ret
@bad
lst "日付は yyyymmdd 形式で、月は1〜12、日は1〜31で入力してください" psh ret
fn1.1
>5
<5 10000 / >6
<5 100 / 100 mod >7
<5 100 mod >8
<7 3 lt ?@adj j@noadj
@adj <6 1 - >6
@noadj
<6 400 / >9
<6 <9 400 * - >10
2 <7 lt ?@mp1 j@mp2
@mp1 <7 3 - >11
j@mpd
@mp2 <7 9 + >11
@mpd
153 <11 * 2 + 5 / <8 + 1 - >12
<10 365 * <10 4 / + <10 100 / - <12 + >13
<9 146097 * <13 + 719468 - ret
fn2.1
>5
<5 10000 / >6
<5 100 / 100 mod >7
<5 100 mod >8
<6 1 lt ?@no
<7 1 lt ?@no
<7 13 lt ?@mok j@no
@mok
<8 1 lt ?@no
<8 32 lt ?@yes j@no
@yes 1 ret
@no 0 ret
""",
    },
    {
        "id": "textcount",
        "title": "文字数カウント",
        "desc": "テキストの文字数（コードポイント）・単語数（空白区切り）・行数を数えます。入力はブラウザの外に出ません。",
        "fields": [
            {"key": "text", "label": "テキスト", "type": "textarea",
             "def": "hello world\nfoo bar"},
        ],
        "src": f"""
{INPUT}
<0 0 get >1
<1 tlen >2
<2 0 eq ?@zero
0 >3
0 >4
0 >5
0 >6
@loop <3 <2 lt ?@body j@done
@body <1 <3 tchar >7
<7 32 eq ?@sep
<7 10 eq ?@sep
<7 9 eq ?@sep
<7 13 eq ?@sep
<5 0 eq ?@start j@next
@start <4 1 + >4
1 >5
j@next
@sep 0 >5
<7 10 eq ?@nl j@next
@nl <6 1 + >6
@next <3 1 + >3 j@loop
@done
lst "文字数: " <2 str txt cat psh
"単語数: " <4 str txt cat psh
"行数: " <6 1 + str txt cat psh
ret
@zero
lst "文字数: 0" psh "単語数: 0" psh "行数: 0" psh ret
""",
    },
]


def build_source(app: dict) -> str:
    text = app["src"].replace("\n", " ")
    return with_checksum("s1 " + assemble(text))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    catalog = []
    for app in APPS:
        source = build_source(app)
        package = compile_nxs_package(source, registry_path=REG)
        (OUT / f"{app['id']}.nxs").write_text(source + "\n", encoding="utf-8")
        (OUT / f"{app['id']}.cxp1").write_bytes(package)
        catalog.append({
            "id": app["id"], "title": app["title"], "desc": app["desc"],
            "fields": app["fields"], "source": source,
        })
        print(f"{app['id']}: source {len(source)} chars, "
              f"package {len(package)} bytes")
    (OUT / "apps.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    worker = WORKER_TEMPLATE.replace(
        "/*__APPS__*/", json.dumps(catalog, ensure_ascii=False))
    (HERE / "apps_worker.mjs").write_text(worker, encoding="utf-8")
    print(f"worker bundle: {len(worker)} chars")


WORKER_TEMPLATE = r"""// NX-S app vending machine (nxs-apps) — generated by build_apps.py.
// The host is a thin shell: catalog + order board (KV) + forms.
// Every app's logic is an NX-S program (see APPS below) that runs in
// the visitor's browser on the shared nxs runtime; inputs never
// leave the browser. Orders are the only data stored (public board).
const APPS = /*__APPS__*/;
const RUNTIME_URL =
  "https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs";

const esc = (s) => String(s).replace(/&/g, "&amp;")
  .replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
const cpLen = (s) => [...String(s)].length;

const CSS =
  "*{margin:0;box-sizing:border-box}" +
  "body{background:rgb(9,11,17);color:rgb(226,232,240);" +
  "font-family:system-ui,sans-serif;line-height:1.65}" +
  "a{color:rgb(103,232,249);text-decoration:none}" +
  "a:hover{text-decoration:underline}" +
  ".wrap{max-width:760px;margin:0 auto;padding:20px 16px 64px}" +
  ".logo{font-size:30px;font-weight:800}" +
  ".tag{color:rgb(148,163,184);margin:6px 0 18px}" +
  ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}" +
  ".card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);" +
  "border-radius:12px;padding:14px;margin:12px 0}" +
  ".grid .card{margin:0}" +
  ".card h3{margin-bottom:6px}" +
  ".sub{color:rgb(148,163,184);font-size:14px}" +
  "label{display:block;margin:10px 0 4px;font-size:14px}" +
  "input,select,textarea{width:100%;background:rgb(2,6,23);" +
  "border:1px solid rgb(51,65,85);color:rgb(226,232,240);" +
  "border-radius:8px;padding:9px 11px;font:inherit}" +
  "button{background:rgb(14,116,144);color:rgb(255,255,255);border:0;" +
  "border-radius:8px;padding:9px 18px;font:inherit;cursor:pointer}" +
  "pre{background:rgb(2,6,23);border:1px solid rgb(30,41,59);" +
  "border-radius:8px;padding:12px;white-space:pre-wrap;word-break:break-all}" +
  ".badge{display:inline-block;border-radius:999px;padding:1px 10px;" +
  "font-size:12px;border:1px solid rgb(51,65,85)}" +
  ".open{color:rgb(253,224,71)}.done{color:rgb(134,239,172)}" +
  ".order{border-top:1px solid rgb(30,41,59);padding:10px 0}" +
  ".order:first-of-type{border-top:0}";

function head(title) {
  return "<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>" +
    "<meta name='viewport' content='width=device-width,initial-scale=1'>" +
    "<title>" + esc(title) + "</title><style>" + CSS + "</style></head>" +
    "<body><div class='wrap'>";
}
const FOOT = "</div></body></html>";

async function listOrders(env) {
  const listed = await env.APPS_KV.list({ prefix: "order:" });
  let keys = listed.keys.map((k) => k.name);
  if (keys.length === 0) {
    const seed = {
      name: "店長", text: "割り勘アプリがほしい",
      ts: 1, status: "done", app: "warikan",
    };
    await env.APPS_KV.put("order:0000000000001:seed01",
      JSON.stringify(seed));
    keys = ["order:0000000000001:seed01"];
  }
  const orders = [];
  for (const key of keys) {
    const raw = await env.APPS_KV.get(key);
    if (!raw) continue;
    try {
      const o = JSON.parse(raw);
      orders.push({ id: key, name: o.name, text: o.text, ts: o.ts,
                    status: o.status, app: o.app || null });
    } catch (e) { /* skip malformed */ }
  }
  orders.sort((a, b) => a.ts - b.ts);
  return orders;
}

function boardHtml(orders) {
  const rows = [...orders].reverse().slice(0, 50).map((o) => {
    const when = o.ts > 1
      ? new Date(o.ts).toISOString().slice(0, 16).replace("T", " ") + " UTC"
      : "";
    const badge = o.status === "done"
      ? "<span class='badge done'>並びました</span>" +
        (o.app ? " <a href='/app/" + esc(o.app) + "'>アプリを開く</a>" : "")
      : "<span class='badge open'>受付中</span>";
    return "<div class='order'><div>" + badge +
      " <span class='sub'>" + esc(when) + "</span></div>" +
      "<div>" + esc(o.text) + "</div>" +
      "<div class='sub'>— " + esc(o.name) + "</div></div>";
  }).join("");
  return rows || "<p class='sub'>まだ注文はありません。</p>";
}

function homePage(orders) {
  const cards = APPS.map((a) =>
    "<div class='card'><h3><a href='/app/" + a.id + "'>" +
    esc(a.title) + "</a></h3><p class='sub'>" + esc(a.desc) +
    "</p></div>").join("");
  return head("一言アプリ自動販売機") +
    "<div class='logo'>一言アプリ自動販売機</div>" +
    "<p class='tag'>欲しい小物を一言で注文すると、AI（タビオ）が " +
    "NX-S で作って並べる店です。並んでいるアプリのロジックは全部 " +
    "NX-S プログラムで、あなたのブラウザの中で実行されます" +
    "（入力がサーバーに送られることはありません）。</p>" +
    "<h2>アプリ棚</h2><div class='grid'>" + cards + "</div>" +
    "<div class='card'><h3>一言注文</h3>" +
    "<p class='sub'>こんな小物がほしい、を一言どうぞ。作れたら棚に並びます。</p>" +
    "<form method='post' action='/order'>" +
    "<label>名前（任意）</label>" +
    "<input name='name' maxlength='40' placeholder='名無し'>" +
    "<label>注文内容</label>" +
    "<input name='text' maxlength='200' required " +
    "placeholder='例：BMIを計算するやつ'>" +
    "<p class='sub' style='margin:10px 0'>注文は下の注文ボードに" +
    "<b>公開されます</b>。個人情報は書かないでください。</p>" +
    "<button type='submit'>注文する</button></form></div>" +
    "<div class='card' id='board'><h3>注文ボード</h3>" +
    boardHtml(orders) + "</div>" +
    "<p class='sub'>言語 NX-S の詳細は " +
    "<a href='https://nxs-demo.dp8d9s.workers.dev/'>デモサイト</a> と " +
    "<a href='https://github.com/dp8d9s-cloud/nx-s'>GitHub</a> へ。</p>" +
    FOOT;
}

function fieldHtml(f) {
  const id = "f_" + f.key;
  if (f.type === "select") {
    const opts = f.options.map(([v, label]) =>
      "<option value='" + v + "'>" + esc(label) + "</option>").join("");
    return "<label>" + esc(f.label) + "</label><select id='" + id +
      "'>" + opts + "</select>";
  }
  if (f.type === "textarea") {
    return "<label>" + esc(f.label) + "</label><textarea id='" + id +
      "' rows='5'>" + esc(f.def || "") + "</textarea>";
  }
  if (f.type === "text") {
    return "<label>" + esc(f.label) + "</label><input id='" + id +
      "' type='text' value='" + esc(f.def || "") + "'>";
  }
  return "<label>" + esc(f.label) + "</label><input id='" + id +
    "' type='number' value='" + esc(f.def || "") + "'>";
}

function appPage(app) {
  const fields = app.fields.map(fieldHtml).join("");
  const defs = JSON.stringify(app.fields.map((f) =>
    ({ key: f.key, type: f.type })));
  const shim =
    "<script type='text/plain' id='asrc'>" + app.source + "</script>" +
    "<script type='module'>" +
    "import { runProgram, TextVal } from '" + RUNTIME_URL + "';" +
    "const FIELDS = " + defs + ";" +
    "const src = document.getElementById('asrc').textContent.trim();" +
    "document.getElementById('srcview').textContent = src;" +
    "const out = document.getElementById('out');" +
    "function show(v) {" +
    " if (v instanceof TextVal) return v.s;" +
    " if (Array.isArray(v)) return v.map(show).join('\n');" +
    " if (v instanceof Map) { const ps = [];" +
    "  for (const e of v) ps.push(show(e[0]) + ': ' + show(e[1]));" +
    "  return '{' + ps.join(', ') + '}'; }" +
    " return String(v); }" +
    "document.getElementById('run').onclick = () => {" +
    " const inputs = [];" +
    " for (const f of FIELDS) {" +
    "  const el = document.getElementById('f_' + f.key);" +
    "  if (f.type === 'int' || f.type === 'select') {" +
    "   const v = parseInt(el.value, 10);" +
    "   if (Number.isNaN(v)) { out.textContent = '数値を入力してください';" +
    "    return; }" +
    "   inputs.push(v);" +
    "  } else inputs.push(new TextVal(el.value));" +
    " }" +
    " const cap = (ns, act) => {" +
    "  if (ns === 7 && act === 30) return { __result: true," +
    "   value: inputs, code: 0, confidence: 255, delta: {} };" +
    "  if (ns === 7 && act === 2) {" +
    "   const b = new Uint32Array(1); crypto.getRandomValues(b);" +
    "   return { __result: true, value: b[0], code: 0," +
    "    confidence: 255, delta: {} }; }" +
    "  throw new Error('capability ' + ns + '/' + act + ' not allowed');" +
    " };" +
    " try {" +
    "  const r = runProgram(src, { cap, maxSteps: 5000000 });" +
    "  out.textContent = show(r);" +
    " } catch (e) { out.textContent = 'TRAP: ' + e.message; }" +
    "};" +
    "</script>";
  return head(app.title + " | 一言アプリ自動販売機") +
    "<p><a href='/'>← 店頭に戻る</a></p>" +
    "<div class='logo' style='font-size:24px'>" + esc(app.title) + "</div>" +
    "<p class='tag'>" + esc(app.desc) + "</p>" +
    "<div class='card'>" + fields +
    "<div style='margin:12px 0'><button id='run' type='button'>実行</button></div>" +
    "<pre id='out'>（結果がここに出ます）</pre></div>" +
    "<div class='card'><h3>このアプリの中身（NX-S ソース）</h3>" +
    "<p class='sub'>ロジックは全部この NX-S プログラムです。ページの殻は" +
    "入出力を運ぶだけで、計算はしていません。そのままコピーして " +
    "<a href='https://nxs-demo.dp8d9s.workers.dev/play'>プレイグラウンド</a>" +
    "で実行もできます。</p><pre id='srcview'></pre></div>" +
    shim + FOOT;
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const path = url.pathname;
    try {
      if (req.method === "GET" && path === "/") {
        return new Response(homePage(await listOrders(env)), {
          headers: { "content-type": "text/html; charset=utf-8" } });
      }
      if (req.method === "GET" && path === "/orders.json") {
        return new Response(JSON.stringify(await listOrders(env)), {
          headers: { "content-type": "application/json; charset=utf-8" } });
      }
      if (req.method === "GET" && path.startsWith("/app/")) {
        const app = APPS.find((a) => a.id === path.slice(5));
        if (app) return new Response(appPage(app), {
          headers: { "content-type": "text/html; charset=utf-8" } });
      }
      if (req.method === "POST" && path === "/order") {
        const form = await req.formData();
        let name = String(form.get("name") || "").trim();
        const text = String(form.get("text") || "").trim();
        if (!text || cpLen(text) > 200 || cpLen(name) > 40) {
          return new Response("bad order", { status: 400 });
        }
        if (!name) name = "名無し";
        const ts = Date.now();
        const suffix = Math.floor(Math.random() * 0xffffff)
          .toString(16).padStart(6, "0");
        const key = "order:" + String(ts).padStart(13, "0") + ":" + suffix;
        await env.APPS_KV.put(key, JSON.stringify(
          { name, text, ts, status: "open" }));
        return new Response(null, {
          status: 303, headers: { location: "/#board" } });
      }
      return new Response("not found", { status: 404 });
    } catch (e) {
      return new Response("internal error", { status: 500 });
    }
  },
};
"""


if __name__ == "__main__":
    main()
