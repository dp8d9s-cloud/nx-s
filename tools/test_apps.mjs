// Unit tests for the vending-machine apps: drives each app's NX-S
// source (apps/apps.json, built by build_apps.py) through the shared
// nxs.mjs runtime with a mock host, mirroring the browser shim in
// apps_worker.mjs exactly (cap 7/30 = input list, cap 7/2 = random).
// Run: node test_apps.mjs
import { readFileSync } from "node:fs";
import { runProgram, TextVal } from "./nxs.mjs";

const catalog = JSON.parse(
  readFileSync(new URL("./apps/apps.json", import.meta.url), "utf8"));
const byId = Object.fromEntries(catalog.map((a) => [a.id, a]));

let pass = 0, fail = 0;
function check(name, cond, extra = "") {
  if (cond) { pass++; console.log("OK ", name); }
  else { fail++; console.log("NG ", name, extra); }
}
function show(v) {
  if (v instanceof TextVal) return v.s;
  if (Array.isArray(v)) return v.map(show).join("\n");
  return String(v);
}

// randoms: deterministic stub sequence for the password app.
let stubQueue = [];
function run(id, inputs) {
  const cap = (ns, act) => {
    if (ns === 7 && act === 30) return { __result: true, value: inputs,
      code: 0, confidence: 255, delta: {} };
    if (ns === 7 && act === 2) return { __result: true,
      value: stubQueue.length ? stubQueue.shift() : 0,
      code: 0, confidence: 255, delta: {} };
    throw new Error("unexpected cap " + ns + "/" + act);
  };
  return show(runProgram(byId[id].source, { cap, maxSteps: 5000000 }));
}
const T = (s) => new TextVal(s);

// --- warikan -------------------------------------------------------------
check("warikan 10000/3",
  run("warikan", [10000, 3]) ===
  "1人あたり 3334 円\n集める総額 10002 円\n余り 2 円",
  run("warikan", [10000, 3]));
check("warikan 9000/3",
  run("warikan", [9000, 3]) ===
  "1人あたり 3000 円\n集める総額 9000 円\n余り 0 円");
check("warikan people=0",
  run("warikan", [100, 0]) ===
  "金額は0以上、人数は1以上で入力してください");

// --- lottery -------------------------------------------------------------
function parkMillerWinner(n, seed) {
  let st = ((seed % 2147483646) + 2147483646) % 2147483646 + 1;
  for (let i = 0; i < 3; i++) st = (st * 48271) % 2147483647;
  return st % n;
}
{
  const names = ["たろう", "はなこ", "じろう", "さくら", "けん"];
  const w = names[parkMillerWinner(5, 42)];
  const got = run("lottery", [T(names.join(",")), 42]);
  check("lottery seed42", got ===
    `当選者: ${w}\n参加者数: 5\nシード: 42\n` +
    "同じ参加者とシードで、必ず同じ結果になります", got);
  const got2 = run("lottery", [T(names.join(",")), 42]);
  check("lottery deterministic", got === got2);
  const w3 = ["a", "b", "c"][parkMillerWinner(3, 7)];
  check("lottery spaces seed7",
    run("lottery", [T("a b c"), 7]).startsWith("当選者: " + w3 + "\n"));
  check("lottery empty",
    run("lottery", [T(""), 1]) === "参加者が空です");
  check("lottery mixed separators",
    run("lottery", [T("x, y,,z"), 3]).includes("参加者数: 3"));
}

// --- password ------------------------------------------------------------
{
  stubQueue = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];
  check("password plain", run("password", [12, 0]) === "abcdefghijkl",
    run("password", [12, 0]));
  stubQueue = [62, 63, 64, 65, 66, 67, 68, 69];
  check("password symbols", run("password", [8, 1]) === "!$%&*+-=");
  stubQueue = [];
  check("password bad length",
    run("password", [0, 0]) ===
    "文字数は1から128の間で指定してください");
}

// --- convert -------------------------------------------------------------
function fstr(a) {
  let s = a.toFixed(6);
  if (s.includes(".")) s = s.replace(/0+$/, "").replace(/\.$/, "");
  if (s === "-0" || s === "") s = "0";
  return s;
}
check("convert km->mile",
  run("convert", [T("10.5"), 1]) === "10.5 km = " + fstr(10.5 * 0.621371) + " mile",
  run("convert", [T("10.5"), 1]));
check("convert C->F",
  run("convert", [T("100"), 5]) === "100 ℃ = 212 ℉");
check("convert F->C",
  run("convert", [T("32"), 6]) === "32 ℉ = 0 ℃");
check("convert -40 C->F",
  run("convert", [T("-40"), 5]) === "-40 ℃ = -40 ℉");
check("convert kg->lb frac",
  run("convert", [T("0.5"), 3]) === "0.5 kg = " + fstr(0.5 * 2.204623) + " lb");

// --- days ----------------------------------------------------------------
function epochDays(d) {
  const y = Math.floor(d / 10000), m = Math.floor(d / 100) % 100,
        dd = d % 100;
  return Date.UTC(y, m - 1, dd) / 86400000;
}
{
  const diff = epochDays(20280101) - epochDays(20270101);
  check("days 2027->2028",
    run("days", [20270101, 20280101]) ===
    `日数差（第2 − 第1）: ${diff} 日\n絶対値: ${Math.abs(diff)} 日`,
    run("days", [20270101, 20280101]));
  check("days reverse",
    run("days", [20280101, 20270101]) ===
    `日数差（第2 − 第1）: ${-diff} 日\n絶対値: ${Math.abs(diff)} 日`);
  check("days epoch+1",
    run("days", [19700101, 19700102]) ===
    "日数差（第2 − 第1）: 1 日\n絶対値: 1 日");
  check("days leap",
    run("days", [20240228, 20240301]) ===
    "日数差（第2 − 第1）: 2 日\n絶対値: 2 日");
  check("days invalid month",
    run("days", [20271301, 20270101]) ===
    "日付は yyyymmdd 形式で、月は1〜12、日は1〜31で入力してください");
}

// --- textcount -----------------------------------------------------------
check("textcount basic",
  run("textcount", [T("hello world\nfoo bar")]) ===
  "文字数: 19\n単語数: 4\n行数: 2",
  run("textcount", [T("hello world\nfoo bar")]));
check("textcount jp",
  run("textcount", [T("あ い う")]) === "文字数: 5\n単語数: 3\n行数: 1");
check("textcount empty",
  run("textcount", [T("")]) === "文字数: 0\n単語数: 0\n行数: 0");
check("textcount double space",
  run("textcount", [T("a  b")]) === "文字数: 4\n単語数: 2\n行数: 1");
check("textcount trailing newline",
  run("textcount", [T("abc\n")]) === "文字数: 4\n単語数: 1\n行数: 2");

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
