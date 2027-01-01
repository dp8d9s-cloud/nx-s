// Round 15 (item 5): nxfast TEXT charter parity vs nxs.mjs.
// Run: node test_nxfast_text.mjs
import { runProgram, TextVal } from "./nxs.mjs";
import { runFast } from "./nxfast.mjs";

const B36 = "0123456789abcdefghijklmnopqrstuvwxyz";
function chk(body) {
  let s = 0;
  for (const b of new TextEncoder().encode(body)) s += b;
  const v = s % 1296;
  return body + "#" + B36[Math.floor(v / 36)] + B36[v % 36];
}
const norm = (r) => (r instanceof TextVal ? r.s : r);

let failures = 0;
function expect(name, src, want) {
  let a, b, ea = null, eb = null;
  // nxs.mjs trap messages carry the Round 15 "[item N: tok]"
  // diagnostic suffix; nxfast messages are the bare base text.
  const base = (msg) => msg === null ? null : msg.replace(/ \[item [0-9]+: [^\]]*\]$/, "");
  try { a = norm(runProgram(chk(src))); } catch (e) { ea = base(e.message); }
  try { b = norm(runFast(chk(src))); } catch (e) { eb = base(e.message); }
  const ok = ea === eb && (ea !== null || JSON.stringify(a) === JSON.stringify(b))
    && (want === undefined || JSON.stringify(a) === JSON.stringify(want));
  if (!ok) failures++;
  console.log(`${ok ? "PASS" : "FAIL"} ${name}: slow=${JSON.stringify(a ?? ea)} fast=${JSON.stringify(b ?? eb)}`);
}

// TEXT ops parity
expect("cat", 's1 "foo" "bar" cat ret', "foobar");
expect("tlen ascii", 's1 "hello" tlen ret', 5);
expect("tlen codepoints", 's1 "aé中" tlen ret', 3);
expect("tchar", 's1 "abc" 1 tchar ret', 98);
expect("tchar oob traps both", 's1 "abc" 3 tchar ret');
expect("tslice", 's1 "hello world" 0 5 tslice ret', "hello");
expect("tslice oob traps both", 's1 "hi" 0 9 tslice ret');
expect("xeq same", 's1 "zz" "zz" xeq ret', 1);
expect("xeq diff", 's1 "zz" "zy" xeq ret', 0);
expect("cat chain + len", 's1 "ab" "cd" cat "ef" cat tlen ret', 6);
expect("slice of cat", 's1 "foo" "bar" cat 2 5 tslice ret', "oba");
expect("text via dup/swp", 's1 "ab" dup cat ret', "abab");
expect("cat type trap both", 's1 "a" 1 cat ret');
// numeric regression on the fast path
expect("numeric loop still fine",
  "s1 0 >0 1 >1 <1 101 lt ?9 j18 <0 <1 + >0 <1 1 + >1 j4 <0 ret", 5050);
expect("numeric recursion still fine",
  "s1 5 cl1.1 ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret", 120);
// charter boundaries: TEXT into a register / as a call arg traps in
// nxfast only (nxs.mjs allows it) -- assert the fast side traps.
{
  let fastErr = null;
  try { runFast(chk('s1 "a" >0 <0 ret')); } catch (e) { fastErr = e.message; }
  const ok = fastErr !== null && fastErr.includes("registers stay numeric");
  if (!ok) failures++;
  console.log(`${ok ? "PASS" : "FAIL"} charter: text store traps in nxfast (${fastErr})`);
}
{
  let fastErr = null;
  try { runFast(chk('s1 "a" cl1.1 ret fn1.1 ret')); } catch (e) { fastErr = e.message; }
  const ok = fastErr !== null && fastErr.includes("call arguments stay numeric");
  if (!ok) failures++;
  console.log(`${ok ? "PASS" : "FAIL"} charter: text arg traps in nxfast (${fastErr})`);
}

process.exit(failures ? 1 : 0);
