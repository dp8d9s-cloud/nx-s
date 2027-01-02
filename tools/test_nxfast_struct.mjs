// Round 23 (item B): nxfast list/map charter parity vs nxs.mjs.
// Lists and maps are stack-local in nxfast, exactly like TEXT since
// Round 15: they may be built, read and returned on the stack, but
// storing one in a named register, passing one as a call argument,
// or folding over one traps in nxfast (nxs.mjs allows those). The
// two-tier split is preserved: modules with no TEXT and no list/map
// op at all still run on the numeric-only loop.
// Run: node test_nxfast_struct.mjs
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
const base = (msg) => msg === null ? null
  : msg.replace(/ \[item [0-9]+: [^\]]*\]$/, "");

let failures = 0;
function expect(name, src, want) {
  let a, b, ea = null, eb = null;
  try { a = norm(runProgram(chk(src))); } catch (e) { ea = base(e.message); }
  try { b = norm(runFast(chk(src))); } catch (e) { eb = base(e.message); }
  const ok = ea === eb && (ea !== null || JSON.stringify(a) === JSON.stringify(b))
    && (want === undefined || JSON.stringify(a) === JSON.stringify(want));
  if (!ok) failures++;
  console.log(`${ok ? "PASS" : "FAIL"} ${name}: slow=${JSON.stringify(a ?? ea)} fast=${JSON.stringify(b ?? eb)}`);
}
function expectFastTrap(name, src, needle) {
  let eb = null;
  try { runFast(chk(src)); } catch (e) { eb = e.message; }
  const ok = eb !== null && eb.includes(needle);
  if (!ok) failures++;
  console.log(`${ok ? "PASS" : "FAIL"} ${name}: fast trap=${JSON.stringify(eb)}`);
}

// lists
expect("psh/len", "s1 lst 1 psh 2 psh 3 psh len ret", 3);
expect("get", "s1 lst 10 psh 20 psh 30 psh 1 get ret", 20);
expect("get oob traps both", "s1 lst 10 psh 5 get ret");
expect("get negative traps both", "s1 lst 10 psh -1 get ret");
expect("pop", "s1 lst 10 psh 20 psh pop ret", 20);
expect("pop shrinks list", "s1 lst 10 psh 20 psh dup pop drp len ret", 1);
expect("pop empty traps both", "s1 lst pop ret");
expect("rev is a copy", "s1 lst 1 psh 2 psh 3 psh dup rev drp 0 get ret", 1);
expect("rev order", "s1 lst 1 psh 2 psh 3 psh rev 0 get ret", 3);
expect("sort", "s1 lst 3 psh 1 psh 2 psh sort 1 get ret", 2);
expect("sort is a copy", "s1 lst 3 psh 1 psh dup sort drp 0 get ret", 3);
expect("sort text traps both", 's1 lst "a" psh sort ret');
expect("lset", "s1 lst 1 psh 2 psh 0 99 lset 0 get ret", 99);
expect("lset oob traps both", "s1 lst 1 psh 5 9 lset ret");
expect("len of non-list traps both", "s1 5 len ret");
expect("psh on non-list traps both", "s1 5 6 psh ret");
expect("nested lists", "s1 lst lst 7 psh psh 0 get 0 get ret", 7);
expect("list of text", 's1 lst "ab" psh "c" psh 0 get tlen ret', 2);
expect("sum", "s1 lst 1 psh 2 psh 3 psh 4 psh sum ret", 10);
expect("sum empty", "s1 lst sum ret", 0);
expect("sum float traps both", "s1 lst 1.5 psh sum ret");
expect("sum text traps both", 's1 lst "a" psh sum ret');
expect("sum non-list traps both", "s1 5 sum ret");

// maps
expect("set/get", 's1 map "a" 1 set "b" 2 set "b" mget ret', 2);
expect("int keys", "s1 map 1 100 set 2 200 set 2 mget ret", 200);
expect("overwrite keeps size", 's1 map "a" 1 set "a" 3 set mlen ret', 1);
expect("mlen", 's1 map "a" 1 set "b" 2 set mlen ret', 2);
expect("has", 's1 map "a" 1 set "a" has ret', 1);
expect("has missing", 's1 map "a" 1 set "z" has ret', 0);
expect("mget missing traps both", 's1 map "zz" mget ret');
expect("mdel", 's1 map "a" 1 set "b" 2 set dup "a" mdel mlen ret', 1);
expect("mdel missing traps both", 's1 map "a" 1 set d"zz" ret');
expect("fused set/get", 's1 map 1 s"a" 2 s"b" g"a" ret', 1);
expect("fused has", 's1 map 1 s"a" h"a" ret', 1);
expect("fused has missing", 's1 map 1 s"a" h"z" ret', 0);
expect("fused del", 's1 map 1 s"a" 2 s"b" dup d"a" mlen ret', 1);
expect("mvals sum", 's1 map "a" 10 set "b" 20 set mvals sum ret', 30);
expect("mvals order", 's1 map "b" 20 set "a" 10 set mvals 0 get ret', 20);
expect("mkeys len", 's1 map "a" 10 set "b" 20 set mkeys len ret', 2);
expect("mkeys are TEXT", 's1 map "a" 10 set "b" 20 set mkeys 1 get ret', "b");
expect("mkeys int keys stay int", "s1 map 5 10 set mkeys 0 get ret", 5);
expect("map on non-map traps both", "s1 lst mlen ret");
expect("nested map in list", 's1 lst map "a" 42 set psh 0 get "a" mget ret', 42);

// fold (numeric charter range)
expect("fold add", "s1 lst 1 psh 2 psh 3 psh 4 psh 0 f1 fold ret fn1.2 + ret", 10);
expect("fold mul", "s1 lst 1 psh 2 psh 3 psh 4 psh 1 f1 fold ret fn1.2 * ret", 24);
expect("fold empty keeps init", "s1 lst 42 f1 fold ret fn1.2 + ret", 42);
expect("fold bad argc traps both", "s1 lst 1 psh 0 f1 fold ret fn1.1 ret");
expect("fold unknown fid traps both", "s1 lst 1 psh 0 f9 fold ret fn1.2 + ret");
expect("fold non-list traps both", "s1 5 0 f1 fold ret fn1.2 + ret");

// numeric path regression (plainFree modules keep the old loop)
expect("numeric loop", "s1 0 >0 1 >1 <1 101 lt ?9 j18 <0 <1 + >0 <1 1 + >1 j4 <0 ret", 5050);
expect("numeric recursion", "s1 5 cl1.1 ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret", 120);
expect("text still fine", 's1 "foo" "bar" cat ret', "foobar");

// charter boundaries: structured values stay stack-local in nxfast
expectFastTrap("list into register", "s1 lst >0 <0 len ret",
  "registers stay numeric");
expectFastTrap("map into register", "s1 map >0 <0 mlen ret",
  "registers stay numeric");
expectFastTrap("list as call argument", "s1 lst cl1.1 ret fn1.1 len ret",
  "call arguments stay numeric");
expectFastTrap("fold over list accumulator",
  "s1 lst 1 psh lst f1 fold ret fn1.2 + ret",
  "fold values stay numeric");
expectFastTrap("fold over text elements",
  's1 lst "a" psh 0 f1 fold ret fn1.2 + ret',
  "fold values stay numeric");

console.log(failures === 0 ? "ALL PASS" : `${failures} FAILURES`);
process.exit(failures === 0 ? 0 : 1);
