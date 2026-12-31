// Cross-runtime equivalence checks for the JS NX-S runtime.
// Run: node test_nxs_js.mjs  (expects the same outputs as the Python VM)
import { runProgram, runPage } from "./nxs.mjs";
import { readFileSync } from "fs";

const B36 = "0123456789abcdefghijklmnopqrstuvwxyz";
function chk(body) {
  let s = 0;
  for (const b of new TextEncoder().encode(body)) s += b;
  const v = s % 1296;
  return body + "#" + B36[Math.floor(v / 36)] + B36[v % 36];
}

let failures = 0;
function expect(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures++;
  console.log(`${ok ? "PASS" : "FAIL"} ${name}: ${JSON.stringify(got)}`);
}

expect("factorial", runProgram(chk(
  "s1 5 cl1.1 ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret")), 120);

const demo = readFileSync(new URL("./demo.nxs", import.meta.url), "utf-8").trim();
const req = (path, query = {}) => ({ method: "GET", path, query });
expect("home guest", runPage(demo, req("/")).body,
  "<h1>NX Web Demo</h1><p>Hello, guest!</p><p>Routes: / /bench /data /fact - try ?name=</p>");
expect("fact route", runPage(demo, req("/fact")).body, "<p>5! = 120</p>");
expect("data route", runPage(demo, req("/data")).body, "<p>5+4+3+2+1 = 15</p>");
expect("xss escape", runPage(demo, req("/", { name: "<b>" })).body.includes("&lt;b&gt;"), true);
expect("404 status", runPage(demo, req("/nope")).status, 404);

process.exit(failures ? 1 : 0);
