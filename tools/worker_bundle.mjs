// NX-S interpreter in JavaScript (Node / Workers-compatible core).
// Mirrors the Python reference semantics (nxstack.py + chax_pl_vm.py)
// for the v2.3 item set. TEXT values are wrapped in TextVal so the
// token/text type boundary (the injection wall) is preserved.
class Trap extends Error {}
class TextVal {
  constructor(s) { this.s = s; }
  toString() { return this.s; }
}
class BuilderVal {
  constructor() { this.parts = []; this.chars = 0; }
}

const TOKEN_RE = /^[-A-Za-z0-9._:+]{1,48}$/;
const MAX_ITEMS = 4096;
const MAX_TEXT = 32768;

function checksum(body) {
  let sum = 0;
  for (const b of new TextEncoder().encode(body)) sum += b;
  const B36 = "0123456789abcdefghijklmnopqrstuvwxyz";
  const v = sum % 1296;
  return B36[Math.floor(v / 36)] + B36[v % 36];
}

function scan(text) {
  const hash = text.lastIndexOf("#");
  if (hash === -1) throw new Trap("missing checksum");
  const body = text.slice(0, hash);
  const chk = text.slice(hash + 1).trim();
  if (chk !== checksum(body) && chk !== checksum(body.trim()))
    throw new Trap("checksum mismatch");
  const src = body.trim();
  const tokens = [];
  let i = 0;
  while (i < src.length) {
    if (src[i] === " ") { i++; continue; }
    if (src.startsWith("sw{", i)) {
      let j = i + 3, inLit = false;
      while (j < src.length) {
        const ch = src[j];
        if (inLit) {
          if (ch === "\\") { j += 2; continue; }
          if (ch === '"') inLit = false;
        } else if (ch === '"') inLit = true;
        else if (ch === "}") break;
        j++;
      }
      if (j >= src.length) throw new Trap("unterminated switch");
      tokens.push(src.slice(i, j + 1));
      i = j + 1;
      continue;
    }
    if (src[i] === '"') {
      let j = i + 1;
      while (j < src.length) {
        if (src[j] === "\\") { j += 2; continue; }
        if (src[j] === '"') break;
        j++;
      }
      if (j >= src.length) throw new Trap("unterminated literal");
      tokens.push(src.slice(i, j + 1));
      i = j + 1;
      continue;
    }
    let j = i;
    while (j < src.length && src[j] !== " ") j++;
    tokens.push(src.slice(i, j));
    i = j;
  }
  if (tokens[0] !== "s1") throw new Trap("missing s1 header");
  return tokens.slice(1);
}

function parseSections(tokens) {
  const sections = [{ fid: 0, argc: 0, items: [] }];
  for (const tok of tokens) {
    const m = /^fn([0-9]+)\.([0-9]+)$/.exec(tok);
    if (m) {
      sections.push({ fid: Number(m[1]), argc: Number(m[2]), items: [] });
    } else {
      sections[sections.length - 1].items.push(tok);
    }
  }
  return sections;
}

// Map keys follow the Python VM's dict semantics: keys compare by
// string content, so a TEXT key and a TOKEN key with the same content
// are the same key.
const keyNorm = (k) => isText(k) ? k.s : k;

const isText = (v) => v instanceof TextVal;
const asText = (v) => {
  if (!isText(v)) throw new Trap("expected TEXT");
  return v.s;
};
const escHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;")
  .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");

// --- nxregex (v2.14): linear-time regex, Thompson NFA simulation.
// Same grammar and semantics as tools/nxregex.py: no backtracking,
// so no ReDoS; unsupported constructs trap instead of mis-matching.
function rxClassPred({ ranges, chars, classes, negated }) {
  return (ch) => {
    let hit = chars.has(ch);
    if (!hit) for (const [lo, hi] of ranges) if (lo <= ch && ch <= hi) { hit = true; break; }
    if (!hit) for (const [name, neg] of classes) {
      let inside;
      if (name === "d") inside = ch >= "0" && ch <= "9";
      else if (name === "w") inside = /[0-9A-Za-z_]/.test(ch);
      else inside = " \t\n\r\x0b\x0c".includes(ch);
      if (inside !== neg) { hit = true; break; }
    }
    return hit !== negated;
  };
}
function rxParse(pattern) {
  if (Array.from(pattern).length > 128) throw new Trap("pattern too long");
  const s = Array.from(pattern);
  let i = 0;
  const peek = () => (i < s.length ? s[i] : "");
  function escape(inClass) {
    if (i >= s.length) throw new Trap("trailing backslash");
    const ch = s[i++];
    if ("dwsDWS".includes(ch)) {
      const name = ch.toLowerCase(), neg = ch === ch.toUpperCase();
      if (inClass) return ["class", name, neg];
      return ["pred", rxClassPred({ ranges: [], chars: new Set(), classes: [[name, neg]], negated: false })];
    }
    const lit = { n: "\n", t: "\t", r: "\r" }[ch] ?? ch;
    return inClass ? ["char", lit] : ["pred", (c) => c === lit];
  }
  function expand(node, lo, hi) {
    if (hi === null) {
      if (lo === 0) return ["star", node];
      return ["seq", [...Array(lo - 1).fill(node), ["plus", node]]];
    }
    const parts = [...Array(lo).fill(node),
                   ...Array(hi - lo).fill(["opt", node])];
    if (!parts.length) return ["seq", []];
    return parts.length === 1 ? parts[0] : ["seq", parts];
  }
  function atom() {
    const ch = s[i];
    if (ch === "(") {
      i++;
      const node = alt();
      if (peek() !== ")") throw new Trap("unterminated group");
      i++;
      return node;
    }
    if (ch === "[") return ["pred", parseClass()];
    if (ch === ".") { i++; return ["pred", rxClassPred({ ranges: [], chars: new Set(), classes: [], negated: true })]; }
    if (ch === "^") { i++; return ["bol"]; }
    if (ch === "$") { i++; return ["eol"]; }
    if (ch === "\\") { i++; return escape(false); }
    if ("*+?{".includes(ch)) throw new Trap("quantifier without atom");
    i++;
    return ["pred", (c) => c === ch];
  }
  function parseClass() {
    i++; // [
    let negated = false;
    if (peek() === "^") { negated = true; i++; }
    const ranges = [], chars = new Set(), classes = [];
    let first = true;
    for (;;) {
      if (i >= s.length) throw new Trap("unterminated class");
      if (s[i] === "]" && !first) { i++; break; }
      first = false;
      let lo;
      if (s[i] === "\\") {
        i++;
        const node = escape(true);
        if (node[0] === "class") { classes.push([node[1], node[2]]); continue; }
        lo = node[1];
      } else lo = s[i++];
      if (peek() === "-" && i + 1 < s.length && s[i + 1] !== "]") {
        i++;
        let hi = s[i];
        if (hi === "\\") {
          i++;
          const node = escape(true);
          if (node[0] !== "char") throw new Trap("bad range end");
          hi = node[1];
        } else i++;
        if (hi < lo) throw new Trap("range out of order");
        ranges.push([lo, hi]);
      } else chars.add(lo);
    }
    return rxClassPred({ ranges, chars, classes, negated });
  }
  function repeat() {
    const node = atom();
    const ch = peek();
    if (ch === "*" || ch === "+" || ch === "?") {
      i++;
      return expand(node, ...({ "*": [0, null], "+": [1, null], "?": [0, 1] }[ch]));
    }
    if (ch === "{") {
      const j = s.indexOf("}", i);
      if (j === -1) throw new Trap("unterminated {");
      const body = s.slice(i + 1, j).join("");
      let lo, hi;
      if (body.includes(",")) {
        const [a, b] = body.split(",", 2);
        lo = a ? Number(a) : 0;
        hi = b ? Number(b) : null;
      } else { lo = hi = body ? Number(body) : -1; }
      if (!Number.isInteger(lo) || lo < 0 || lo > 1000 ||
          (hi !== null && (!Number.isInteger(hi) || hi < lo || hi > 1000)))
        throw new Trap("bad repeat bounds");
      i = j + 1;
      return expand(node, lo, hi);
    }
    return node;
  }
  function concat() {
    const items = [];
    while (i < s.length && !"|)".includes(peek())) items.push(repeat());
    return ["seq", items];
  }
  function alt() {
    const parts = [concat()];
    while (peek() === "|") { i++; parts.push(concat()); }
    return parts.length === 1 ? parts[0] : ["alt", parts];
  }
  const node = alt();
  if (i !== s.length) throw new Trap("unexpected trailing pattern");
  return node;
}
function rxCompile(pattern) {
  const ast = rxParse(pattern);
  const code = [];
  function emit(node) {
    const [kind, arg] = [node[0], node[1]];
    if (kind === "pred") {
      const pc = code.length;
      code.push(["char", arg, null]);
      return [pc, [[pc, 2]]];
    }
    if (kind === "bol" || kind === "eol") {
      const pc = code.length;
      code.push([kind, null]);
      return [pc, [[pc, 1]]];
    }
    if (kind === "seq") {
      if (!arg.length) {
        const pc = code.length;
        code.push(["jmp", null]);
        return [pc, [[pc, 1]]];
      }
      let [start, outs] = emit(arg[0]);
      for (const sub of arg.slice(1)) {
        const [s2, o2] = emit(sub);
        for (const [pc, slot] of outs) code[pc][slot] = s2;
        outs = o2;
      }
      return [start, outs];
    }
    if (kind === "alt") {
      const starts = [], outs = [];
      for (const sub of arg) {
        const [st, o] = emit(sub);
        starts.push(st);
        outs.push(...o);
      }
      let start = starts[starts.length - 1];
      for (const st of starts.slice(0, -1).reverse()) {
        const pc = code.length;
        code.push(["split", st, start]);
        start = pc;
      }
      return [start, outs];
    }
    if (kind === "star" || kind === "plus" || kind === "opt") {
      const [st, o] = emit(arg);
      const pc = code.length;
      code.push(["split", st, null]);
      if (kind === "star") {
        for (const [p, slot] of o) code[p][slot] = pc;
        return [pc, [[pc, 2]]];
      }
      if (kind === "plus") {
        for (const [p, slot] of o) code[p][slot] = pc;
        return [st, [[pc, 2]]];
      }
      return [pc, [...o, [pc, 2]]];
    }
    throw new Trap("bad regex node");
  }
  const [start, outs] = emit(ast);
  const matchPc = code.length;
  code.push(["match"]);
  for (const [pc, slot] of outs) code[pc][slot] = matchPc;
  if (code.length > 2048) throw new Trap("pattern compiles too large");
  return [start, code];
}
const rxCache = new Map();
function rxSearch(pattern, text) {
  let compiled = rxCache.get(pattern);
  if (!compiled) {
    if (rxCache.size >= 64) rxCache.clear();
    compiled = rxCompile(pattern);
    rxCache.set(pattern, compiled);
  }
  const [startPc, code] = compiled;
  const cps = Array.from(text);
  const n = cps.length;
  function closure(states, pc, start, pos) {
    const stack = [pc];
    while (stack.length) {
      const p = stack.pop();
      if (states.has(p) && states.get(p) <= start) continue;
      states.set(p, start);
      const inst = code[p];
      if (inst[0] === "split") { stack.push(inst[1], inst[2]); }
      else if (inst[0] === "jmp") stack.push(inst[1]);
      else if (inst[0] === "bol") { if (pos === 0) stack.push(inst[1]); }
      else if (inst[0] === "eol") { if (pos === n) stack.push(inst[1]); }
    }
  }
  let states = new Map();
  let best = null;
  for (let pos = 0; pos <= n; pos++) {
    closure(states, startPc, pos, pos);
    for (const [p, st] of states)
      if (code[p][0] === "match" && (best === null || st < best)) best = st;
    if (best !== null) {
      states = new Map([...states].filter(([, st]) => st <= best));
      if ([...states.values()].every((st) => st >= best)) return best;
    }
    if (pos === n) break;
    const ch = cps[pos];
    const nxt = new Map();
    for (const [p, st] of states) {
      const inst = code[p];
      if (inst[0] === "char" && inst[1](ch)) closure(nxt, inst[2], st, pos + 1);
    }
    states = nxt;
  }
  return best === null ? -1 : best;
}

function runProgram(text, { cap = null, pool = [], maxSteps = 200000 } = {}) {
  const sections = parseSections(scan(text));
  const fns = new Map(sections.map((s) => [s.fid, s]));
  let steps = 0;

  let depth = 0;
  function callFn(fid, args) {
    if (++depth > 64) throw new Trap("call depth limit exceeded");
    try {
      return callFnBody(fid, args);
    } finally {
      depth--;
    }
  }

  function callFnBody(fid, args) {
    if (++steps > maxSteps) throw new Trap("step budget");
    const fn = fns.get(fid);
    if (!fn) throw new Trap(`unknown function ${fid}`);
    if (args.length !== fn.argc) throw new Trap("argc mismatch");
    const regs = new Array(16).fill(0);
    args.forEach((v, i) => { regs[i] = v; });
    const stack = [...args];
    const items = fn.items;
    const handlers = [];
    let pc = 0;
    const pop = () => {
      if (!stack.length) throw new Trap("stack underflow");
      return stack.pop();
    };
    let caught = true;
    while (caught) {
      caught = false;
      try {
    while (pc < items.length) {
      if (++steps > maxSteps) throw new Trap("step budget");
      const tok = items[pc++];
      let m;
      if (tok.length >= 2 && tok.startsWith('"')) {
        stack.push(new TextVal(tok.slice(1, -1).replace(/\\(.)/g, "$1")));
      } else if (/^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/.test(tok)) {
        if (!tok.includes(".")) {
          const bi = BigInt(tok);
          if (bi > 9223372036854775807n || bi < -9223372036854775808n)
            throw new Trap("integer literal out of i64 range");
        }
        stack.push(Number(tok));
      } else if (tok.startsWith("^")) {
        const v = pool[Number(tok.slice(1))];
        if (v === undefined) throw new Trap("bad const index");
        stack.push(v);
      } else if (tok === "+" || tok === "-" || tok === "*" || tok === "/") {
        const b = pop(), a = pop();
        if (tok === "/" && b === 0) throw new Trap("division by zero");
        stack.push(tok === "+" ? a + b : tok === "-" ? a - b
          : tok === "*" ? a * b : Math.trunc(a / b));
      } else if (tok === "sort") {
        const a = pop();
        if (!Array.isArray(a) || a.some((v) => typeof v !== "number"))
          throw new Trap("sort requires an int list");
        stack.push([...a].sort((x, y) => x - y));
      } else if (tok === "split") {
        const sep = pop(), a = pop();
        if (!isText(a) || !isText(sep)) throw new Trap("split requires text");
        if (sep.s === "") throw new Trap("split empty separator");
        const parts = a.s.split(sep.s);
        if (parts.length > 4096) throw new Trap("split part limit");
        stack.push(parts.map((p) => new TextVal(p)));
      } else if (tok === "tlen") {
        const a = pop();
        if (!isText(a)) throw new Trap("tlen requires text");
        stack.push(Array.from(a.s).length);
      } else if (tok === "tchar") {
        const i = pop(), a = pop();
        if (!isText(a)) throw new Trap("tchar requires text");
        const chars = Array.from(a.s);
        if (i < 0 || i >= chars.length) throw new Trap("tchar out of range");
        stack.push(chars[i].codePointAt(0));
      } else if (tok === "tslice") {
        const hi = pop(), lo = pop(), a = pop();
        if (!isText(a)) throw new Trap("tslice requires text");
        const chars = Array.from(a.s);
        if (lo < 0 || hi < lo || hi > chars.length) throw new Trap("tslice out of range");
        stack.push(new TextVal(chars.slice(lo, hi).join("")));
      } else if (tok === "mod") {
        const b = pop(), a = pop();
        if (b === 0) throw new Trap("modulo by zero");
        stack.push(a - Math.trunc(a / b) * b);
      } else if (tok === "ne" || tok === "le") {
        const b = pop(), a = pop();
        stack.push(tok === "ne" ? (a !== b ? 1 : 0) : (a <= b ? 1 : 0));
      } else if (tok === "not") {
        stack.push(pop() === 0 ? 1 : 0);
      } else if (tok === "band" || tok === "bor" || tok === "bxor" ||
                 tok === "shl" || tok === "shr") {
        const b = pop(), a = pop();
        if ((tok === "shl" || tok === "shr") && (b < 0 || b > 63))
          throw new Trap("shift count out of range");
        const x = BigInt(Math.trunc(a)), y = BigInt(Math.trunc(b));
        let r;
        if (tok === "band") r = x & y;
        else if (tok === "bor") r = x | y;
        else if (tok === "bxor") r = x ^ y;
        else if (tok === "shl") r = BigInt.asIntN(64, x << y);
        else r = x >> y;
        stack.push(Number(r));
      } else if (tok === "rxf") {
        const pat = pop(), txt = pop();
        if (!isText(txt) || !isText(pat)) throw new Trap("rxf requires text");
        stack.push(rxSearch(pat.s, txt.s));
      } else if (tok === "find") {
        const needle = pop(), a = pop();
        if (!isText(a) || !isText(needle)) throw new Trap("find requires text");
        const bi = a.s.indexOf(needle.s);
        stack.push(bi < 0 ? -1 : Array.from(a.s.slice(0, bi)).length);
      } else if (tok === "pop") {
        const a = pop();
        if (!Array.isArray(a)) throw new Trap("pop requires a list");
        if (a.length === 0) throw new Trap("pop on empty list");
        stack.push(a.pop());
      } else if (tok === "rev") {
        const a = pop();
        if (!Array.isArray(a)) throw new Trap("rev requires a list");
        stack.push([...a].reverse());
      } else if (tok === "f+" || tok === "f-" || tok === "f*" ||
                 tok === "f/" || tok === "flt" || tok === "feq") {
        const b = pop(), a = pop();
        if (tok === "f+") stack.push(a + b);
        else if (tok === "f-") stack.push(a - b);
        else if (tok === "f*") stack.push(a * b);
        else if (tok === "f/") {
          if (b === 0) throw new Trap("float division by zero");
          stack.push(a / b);
        }
        else if (tok === "flt") stack.push(a < b ? 1 : 0);
        else stack.push(a === b ? 1 : 0);
      } else if (tok === "i2f") {
        stack.push(pop());
      } else if (tok === "f2i") {
        const a = pop();
        if (!Number.isFinite(a) || Math.abs(a) >= 9223372036854775808)
          throw new Trap("f2i out of range");
        stack.push(Math.trunc(a));
      } else if (tok === "fsqrt") {
        const a = pop();
        if (a < 0) throw new Trap("fsqrt of negative");
        stack.push(Math.sqrt(a));
      } else if (tok === "fstr") {
        const a = pop();
        if (!Number.isFinite(a)) throw new Trap("fstr of non-finite");
        let s;
        if (Math.abs(a) >= 1e21) s = BigInt(Math.trunc(a)).toString();
        else {
          s = a.toFixed(6);
          if (s.includes(".")) s = s.replace(/0+$/, "").replace(/\.$/, "");
        }
        if (s === "-0" || s === "") s = "0";
        stack.push(new TextVal(s));
      } else if (tok === "jparse") {
        const a = pop();
        if (!isText(a)) throw new Trap("jparse requires text");
        let count = 0;
        let v;
        {
          let d = 0, inStr = false, esc = false;
          for (const ch of a.s) {
            if (inStr) {
              if (esc) esc = false;
              else if (ch === "\\") esc = true;
              else if (ch === '"') inStr = false;
            } else if (ch === '"') inStr = true;
            else if (ch === "[" || ch === "{") {
              if (++d > 128) throw new Trap("JSON too deep");
            } else if (ch === "]" || ch === "}") d--;
          }
        }
        const loneSurrogate =
          /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/;
        try {
          v = JSON.parse(a.s, (k, val) => {
            if (++count > 4096) throw new Trap("JSON too large");
            if (typeof val === "number" && !Number.isFinite(val))
              throw new Trap("JSON non-finite number");
            if (typeof val === "number" && Number.isInteger(val)
                && (val >= 9223372036854775808
                    || val < -9223372036854775808))
              throw new Trap("JSON integer out of i64 range");
            if (typeof k === "string" && loneSurrogate.test(k))
              throw new Trap("JSON key contains a lone surrogate");
            if (typeof val === "string" && loneSurrogate.test(val))
              throw new Trap("JSON string contains a lone surrogate");
            if (val === null) return 0;
            if (typeof val === "boolean") return val ? 1 : 0;
            if (typeof val === "object" && !Array.isArray(val))
              return new Map(Object.entries(val));
            return val;
          });
        } catch (e) {
          if (e instanceof Trap) throw e;
          throw new Trap("invalid JSON");
        }
        stack.push(v);
      } else if (tok === "jstr") {
        const enc = (v, d) => {
          if (d > 32) throw new Trap("too deep for JSON");
          if (typeof v === "number") {
            if (!Number.isFinite(v)) throw new Trap("non-finite");
            return Number.isInteger(v) && Math.abs(v) < 1e15
              ? String(v) : JSON.stringify(v);
          }
          if (isText(v)) return JSON.stringify(v.s);
          if (typeof v === "string") return JSON.stringify(v);
          if (Array.isArray(v))
            return "[" + v.map((x) => enc(x, d + 1)).join(",") + "]";
          if (v instanceof Map) {
            const parts = [];
            for (const [k, val] of v) {
              const ks = isText(k) ? k.s : k;
              if (typeof ks !== "string") throw new Trap("bad JSON key");
              parts.push(JSON.stringify(ks) + ":" + enc(val, d + 1));
            }
            return "{" + parts.join(",") + "}";
          }
          throw new Trap("no JSON form");
        };
        const out = enc(pop(), 0);
        if (out.length > 32768) throw new Trap("JSON output too long");
        stack.push(new TextVal(out));
      } else if (tok === "eq" || tok === "lt") {
        const b = pop(), a = pop();
        stack.push(tok === "eq" ? (a === b ? 1 : 0) : (a < b ? 1 : 0));
      } else if (tok === "teq") {
        const b = pop(), a = pop();
        if (typeof a !== "string" || typeof b !== "string" || isText(a) || isText(b))
          throw new Trap("teq requires tokens");
        stack.push(a === b ? 1 : 0);
      } else if (tok === "xeq") {
        const b = pop(), a = pop();
        stack.push(asText(a) === asText(b) ? 1 : 0);
      } else if (tok === "t2u") {
        const a = pop();
        if (typeof a !== "string" || !/^[0-9]+$/.test(a)) throw new Trap("t2u");
        stack.push(Number(a));
      } else if (tok === "dup") { stack.push(stack[stack.length - 1]); }
      else if (tok === "drp") { pop(); }
      else if (tok === "swp") {
        const b = pop(), a = pop(); stack.push(b, a);
      } else if ((m = /^<([0-9]+)$/.exec(tok))) { stack.push(regs[Number(m[1])]); }
      else if ((m = /^>([0-9]+)$/.exec(tok))) { regs[Number(m[1])] = pop(); }
      else if ((m = /^j([0-9]+)$/.exec(tok))) { pc = Number(m[1]); }
      else if ((m = /^\?([0-9]+)$/.exec(tok))) { if (pop() !== 0) pc = Number(m[1]); }
      else if ((m = /^cap([0-9]+)$/.exec(tok))) {
        const argc = Number(m[1]);
        const args2 = stack.splice(stack.length - argc, argc);
        const act = pop(), ns = pop();
        if (!cap) throw new Trap("no capability host");
        stack.push(cap(ns, act, args2));
      } else if (tok === "ver") {
        const r = stack[stack.length - 1];
        if (!r || r.__result !== true) throw new Trap("verify: not a result");
      } else if (tok === "rc" || tok === "cf") {
        const r = pop();
        if (!r || r.__result !== true) throw new Trap("not a result");
        stack.push(tok === "rc" ? r.code : r.confidence);
      } else if (tok === "dg") {
        const key = pop(), r = pop();
        if (!r || r.__result !== true) throw new Trap("not a result");
        stack.push(r.delta[key]);
      } else if (tok === "val") {
        const r = pop();
        if (!r || r.__result !== true) throw new Trap("not a result");
        stack.push(r.value);
      } else if (tok === "chk") { /* checkpoint: no-op in this runtime */ }
      else if ((m = /^trp([0-9]+)$/.exec(tok))) { throw new Trap(`trap ${m[1]}`); }
      else if (tok === "ret") { return pop(); }
      else if (tok === "lst") { stack.push([]); }
      else if (tok === "bnew") { stack.push(new BuilderVal()); }
      else if (tok === "badd") {
        const v = pop(), b = stack[stack.length - 1];
        if (!(b instanceof BuilderVal)) throw new Trap("badd: not a builder");
        const chunk = asText(v);
        b.chars += chunk.length;
        if (b.chars > 1048576) throw new Trap("builder too large");
        b.parts.push(chunk);
      } else if (tok === "bfin") {
        const b = pop();
        if (!(b instanceof BuilderVal)) throw new Trap("bfin: not a builder");
        const out = b.parts.join("");
        if (out.length > MAX_TEXT) throw new Trap("text too large");
        stack.push(new TextVal(out));
      }
      else if (tok === "lset") {
        const v = pop(), idx = pop(), l = stack[stack.length - 1];
        if (!Array.isArray(l)) throw new Trap("lset requires a list");
        if (!Number.isInteger(idx) || idx < 0 || idx >= l.length)
          throw new Trap("list index out of range");
        l[idx] = v;
      }
      else if (tok === "psh") {
        const v = pop(), l = stack[stack.length - 1];
        if (!Array.isArray(l)) throw new Trap("psh: not a list");
        if (l.length >= MAX_ITEMS) throw new Trap("list too large");
        l.push(v);
      } else if (tok === "get") {
        const idx = pop(), l = pop();
        if (!Array.isArray(l) || idx < 0 || idx >= l.length) throw new Trap("get");
        stack.push(l[idx]);
      } else if (tok === "len") {
        const l = pop();
        if (!Array.isArray(l)) throw new Trap("len: not a list");
        stack.push(l.length);
      } else if (tok === "map") { stack.push(new Map()); }
      else if (tok === "set") {
        const v = pop(), k = pop(), mp = stack[stack.length - 1];
        if (!(mp instanceof Map)) throw new Trap("set: not a map");
        if (mp.size >= MAX_ITEMS) throw new Trap("map too large");
        mp.set(keyNorm(k), v);
      } else if (tok === "mget") {
        const k = pop(), mp = pop();
        if (!(mp instanceof Map) || !mp.has(keyNorm(k))) throw new Trap("mget: missing key");
        stack.push(mp.get(keyNorm(k)));
      } else if (tok === "has") {
        const k = pop(), mp = pop();
        if (!(mp instanceof Map)) throw new Trap("has: not a map");
        stack.push(mp.has(keyNorm(k)) ? 1 : 0);
      } else if (tok === "mlen") {
        const mp = pop();
        if (!(mp instanceof Map)) throw new Trap("mlen: not a map");
        stack.push(mp.size);
      } else if (tok === "mdel") {
        const k = pop(), mp = stack[stack.length - 1];
        if (!(mp instanceof Map)) throw new Trap("mdel: not a map");
        if (!mp.has(keyNorm(k))) throw new Trap("mdel: missing key");
        mp.delete(keyNorm(k));
      } else if (tok === "cat") {
        const b = pop(), a = pop();
        const out = asText(a) + asText(b);
        if (out.length > MAX_TEXT) throw new Trap("text too large");
        stack.push(new TextVal(out));
      } else if (tok === "join") {
        const sep = pop(), l = pop();
        if (!Array.isArray(l)) throw new Trap("join: not a list");
        const parts = l.map((v) => isText(v) ? v.s : String(v));
        const out = parts.join(asText(sep));
        if (out.length > MAX_TEXT) throw new Trap("text too large");
        stack.push(new TextVal(out));
      } else if (tok === "str") {
        const a = pop();
        stack.push(String(Math.trunc(a)));
      } else if (tok === "txt") {
        const a = pop();
        if (typeof a !== "string" || isText(a)) throw new Trap("txt: not a token");
        stack.push(new TextVal(a));
      } else if (tok === "esc") {
        stack.push(new TextVal(escHtml(asText(pop()))));
      } else if (tok === "num") {
        const raw = asText(pop());
        if (!/^[0-9]{1,19}$/.test(raw)) throw new Trap("num: not 1-19 ASCII digits");
        if (BigInt(raw) > 9223372036854775807n) throw new Trap("num: exceeds i64 max");
        stack.push(Number(raw));
      } else if ((m = /^cl([0-9]+)\.([0-9]+)$/.exec(tok))) {
        const argc = Number(m[2]);
        const args2 = stack.splice(stack.length - argc, argc);
        stack.push(callFn(Number(m[1]), args2));
      } else if ((m = /^clv([0-9]+)$/.exec(tok))) {
        const argc = Number(m[1]);
        const fid = pop();
        const args2 = stack.splice(stack.length - argc, argc);
        stack.push(callFn(fid, args2));
      } else if ((m = /^f([0-9]+)$/.exec(tok))) {
        stack.push(Number(m[1]));
      } else if ((m = /^try([0-9]+)$/.exec(tok))) {
        handlers.push({ target: Number(m[1]), depth: stack.length });
      } else if (tok === "endtry") {
        if (!handlers.length) throw new Trap("endtry without try");
        handlers.pop();
      } else if (tok === "tsort") {
        const a = pop();
        if (!Array.isArray(a) || !a.every((x) => isText(x)))
          throw new Trap("tsort requires a text list");
        const cps = (s) => Array.from(s);
        stack.push([...a].sort((x, y) => {
          const xs = cps(x.s), ys = cps(y.s);
          for (let i = 0; i < Math.min(xs.length, ys.length); i++) {
            const d = xs[i].codePointAt(0) - ys[i].codePointAt(0);
            if (d) return d;
          }
          return xs.length - ys.length;
        }));
      } else if (tok.startsWith("sw{")) {
        const disc = pop();
        const inner = tok.slice(3, -1);
        const parts = [];
        let i = 0;
        while (i < inner.length) {
          if (inner[i] === " ") { i++; continue; }
          if (inner[i] === '"') {
            let j = i + 1;
            while (j < inner.length) {
              if (inner[j] === "\\") { j += 2; continue; }
              if (inner[j] === '"') break;
              j++;
            }
            parts.push(inner.slice(i, j + 1));
            i = j + 1;
            continue;
          }
          let j = i;
          while (j < inner.length && inner[j] !== " ") j++;
          parts.push(inner.slice(i, j));
          i = j;
        }
        let jumped = false;
        for (let k = 0; k + 1 < parts.length; k += 2) {
          const v = parts[k], target = Number(parts[k + 1]);
          if (v === "*") { pc = target; jumped = true; break; }
          if (v.startsWith('"')) {
            if (isText(disc) &&
                disc.s === v.slice(1, -1).replace(/\\(.)/g, "$1")) {
              pc = target; jumped = true; break;
            }
          } else if (disc === Number(v)) { pc = target; jumped = true; break; }
        }
        void jumped;
      } else {
        throw new Trap(`unknown item ${tok}`);
      }
    }
      } catch (e) {
        if (e instanceof Trap && handlers.length) {
          const h = handlers.pop();
          stack.length = h.depth;
          stack.push(1);
          pc = h.target;
          caught = true;
        } else throw e;
      }
    }
    throw new Trap("fell off end without ret");
  }

  try {
    return callFn(0, []);
  } catch (e) {
    if (e instanceof RangeError) throw new Trap("resource limit");
    throw e;
  }
}

// Web host equivalent of nxweb.run_page: HOST_REQUEST (ns 7, act 1)
// hands the program the request map; the program returns the response map.
function runPage(source, request) {
  const reqMap = new Map([
    [keyNorm("method"), request.method],
    [keyNorm("path"), new TextVal(request.path)],
    [keyNorm("query"), new Map(Object.entries(request.query ?? {})
      .map(([k, v]) => [keyNorm(k), new TextVal(v)]))],
  ]);
  const cap = (ns, act, _args) => {
    if (ns === 7 && act === 1) return { __result: true, value: reqMap, code: 0, confidence: 255, delta: {} };
    if (ns === 7 && act === 2) {
      const buf = new Uint32Array(1);
      crypto.getRandomValues(buf);
      return { __result: true, value: buf[0], code: 0, confidence: 255, delta: {} };
    }
    if (ns === 7 && act === 3) return { __result: true, value: Math.floor(Date.now() / 1000), code: 0, confidence: 255, delta: {} };
    throw new Trap(`capability ${ns}/${act} not allowed`);
  };
  const res = runProgram(source, { cap });
  if (!(res instanceof Map)) throw new Trap("page must return a map");
  const status = res.get(keyNorm("status"));
  const body = res.get(keyNorm("body"));
  const type = res.get(keyNorm("type"));
  if (!Number.isInteger(status) || status < 100 || status > 599) throw new Trap("bad status");
  if (!isText(body) || body.s.length > 65536) throw new Trap("bad body");
  const ctype = type === undefined ? "text/html; charset=utf-8" : String(type);
  if (!/^[-A-Za-z0-9/;:.+ =]+$/.test(ctype) || /[\r\n]/.test(ctype)) throw new Trap("bad type");
  return { status, body: body.s, type: ctype };
}

const SOURCE = "s1 7 1 cap0 val >0 <0 \"path\" mget >1 <1 \"/\" xeq ?64 <1 \"/game\" xeq ?592 <1 \"/guess\" xeq ?796 <1 \"/omikuji\" xeq ?133 <1 \"/harrier\" xeq ?573 <1 \"/fact\" xeq ?190 <1 \"/fib\" xeq ?290 <1 \"/prime\" xeq ?389 <1 \"/bench\" xeq ?519 <1 \"/about\" xeq ?550 404 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>404 \u2014 \u30da\u30fc\u30b8\u304c\u3042\u308a\u307e\u305b\u3093</h2><p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 <0 \"query\" mget >1 <1 \"name\" has ?77 \"\u30b2\u30b9\u30c8\" >2 j81 <1 \"name\" mget >2 <2 esc >2 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<div class='hero'><div class='logo'>NX-S</div>\" psh \"<p class='tag'>AI\u304c\u66f8\u304f\u305f\u3081\u3060\u3051\u306b\u8a2d\u8a08\u3055\u308c\u305f\u3001\u5b9f\u884c\u3067\u304d\u308b\u8a00\u8a9e\u3002</p></div>\" psh \"<div class='card'><p>\u3088\u3046\u3053\u305d\u3001\" psh <2 psh \" \u3055\u3093\u3002</p><p class='sub'>\u3053\u306e\u30b5\u30a4\u30c8\u306fNX-S\u306e\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30b5\u30fc\u30d0\u30fc\u5074\u3067\u7d44\u307f\u7acb\u3066\u3066\u3044\u307e\u3059\u3002HTML\u3082\u3001\u8a08\u7b97\u3082\u3001\u30eb\u30fc\u30c6\u30a3\u30f3\u30b0\u3082\u5168\u90e8NX-S\u3067\u3059\u3002</p></div>\" psh \"<div class='grid'>\" psh \"<div class='card'><div class='num'>606</div><p>\u751f\u6210\u30c8\u30fc\u30af\u30f3\uff0816\u8ab2\u984c\uff09</p><p class='sub'>Blood\u306f1,152 \u2014 \u7d04\u534a\u5206\u3067\u540c\u3058\u8ab2\u984c\u3092\u5168\u6b63\u89e3</p></div>\" psh \"<div class='card'><div class='num'>5.4 ns</div><p>1\u547d\u4ee4\u3042\u305f\u308a\uff08C\u5909\u63db\uff09</p><p class='sub'>\u30cd\u30a4\u30c6\u30a3\u30d6\u306eBlood\uff086.0 ns\uff09\u3092\u9006\u8ee2 \u2014 \u30a4\u30f3\u30bf\u30d7\u30ea\u30bf\u306e\u58c1\u3092\u8d8a\u3048\u305f</p></div>\" psh \"<div class='card'><div class='num'>16 KB</div><p>\u914d\u5e03\u30d0\u30a4\u30ca\u30ea</p><p class='sub'>Blood\u306f127 KB \u2014 \u7d047.8\u500d\u8efd\u3044</p></div>\" psh \"<div class='card'><div class='num'>9\u52dd0\u6557</div><p>\u5bfeBlood\u5168\u9762\u5bfe\u6c7a\uff08\u4e92\u89d22\uff09</p><p class='sub'>\u30c6\u30ad\u30b9\u30c8\u751f\u6210\u3067\u3082 11.2 vs 12.0 \u00b5s \u3067\u9006\u8ee2 \u2014 \u5168\u8ef8\u3067\u8ca0\u3051\u306a\u3057</p></div>\" psh \"</div>\" psh \"<h2>\u904a\u3093\u3067\u307f\u308b</h2><div class='grid'>\" psh \"<div class='card'><p><b>\u968e\u4e57</b></p><form action='/fact' method='get'><input name='n' type='number' min='0' max='20' value='5'> <button>\u8a08\u7b97</button></form></div>\" psh \"<div class='card'><p><b>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</b></p><form action='/fib' method='get'><input name='n' type='number' min='1' max='90' value='10'> <button>\u8a08\u7b97</button></form></div>\" psh \"<div class='card'><p><b>\u7d20\u6570\u5224\u5b9a</b></p><form action='/prime' method='get'><input name='n' type='number' min='2' max='1000000' value='97'> <button>\u5224\u5b9a</button></form></div>\" psh \"<div class='card'><p><b>NX HARRIER</b></p><p>\u7591\u4f3c3D\u30b7\u30e5\u30fc\u30c6\u30a3\u30f3\u30b0\u3002\u30b2\u30fc\u30e0\u30ed\u30b8\u30c3\u30af\u5168\u90e8\u3092 NX-S \u3067\u66f8\u304d\u3001\u30d6\u30e9\u30a6\u30b6\u3067\u6bce\u30d5\u30ec\u30fc\u30e0\u5b9f\u884c\u3057\u3066\u3044\u307e\u3059\u3002</p><p><a href='/harrier'>\u51fa\u6483\u3059\u308b</a></p></div>\" psh \"<div class='card'><p><b>\u4e09\u76ee\u4e26\u3079</b></p><p>CPU \u3068\u5bfe\u6226\u3002\u76e4\u9762\u306f3\u9032\u6570\u306e\u6570\u5b57\u3072\u3068\u3064\u3067 URL \u306b\u8f09\u3063\u3066\u3044\u307e\u3059\u3002</p><p><a href='/game'>\u5bfe\u6226\u3059\u308b</a></p></div>\" psh \"<div class='card'><p><b>\u6570\u5f53\u3066\u30b2\u30fc\u30e0</b></p><p>\u90e8\u5c4b\u756a\u53f7\u3054\u3068\u306b\u6c7a\u307e\u308b 1\u301c100 \u306e\u6570\u3092\u5f53\u3066\u308b\u30b2\u30fc\u30e0\u3002</p><p><a href='/guess'>\u904a\u3076</a></p></div>\" psh \"</div>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 7 2 cap0 val 5 mod >5 <5 0 eq ?161 <5 1 eq ?164 <5 2 eq ?167 <5 3 eq ?170 \"\u51f6\" >6 j173 \"\u5927\u5409\" >6 j173 \"\u5409\" >6 j173 \"\u4e2d\u5409\" >6 j173 \"\u5c0f\u5409\" >6 j173 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u304a\u307f\u304f\u3058</h2><div class='card'><div class='num'>\" psh <6 psh \"</div><p>NX-S \u306e\u4e71\u6570 capability\uff08HOST_RANDOM\uff09\u3067\u5f15\u3044\u3066\u3044\u307e\u3059\u3002\u958b\u304f\u305f\u3073\u306b\u7d50\u679c\u304c\u5909\u308f\u308a\u307e\u3059\u3002</p><p><a href='/omikuji'>\u3082\u3046\u4e00\u5ea6\u5f15\u304f</a> \uff0f <a href='/'>Home\u3078\u623b\u308b</a></p></div>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 <0 \"query\" mget >1 <1 \"n\" has ?203 5 >5 j208 <1 \"n\" mget num >5 <5 20 swp lt ?275 <5 cl1.1 >6 lst >7 <5 0 eq ?225 <5 >8 j227 1 >8 <8 0 eq ?240 <7 <8 psh >7 <8 1 - >8 j227 <7 \" \u00d7 \" join >7 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u968e\u4e57</h2><div class='card'><p class='num'>\" psh <7 psh \" = \" psh <6 str txt psh \"</p><p class='sub'>\" psh <5 str txt psh \"! \u3092\u518d\u5e30\u95a2\u6570\u3067\u8a08\u7b97\u3057\u307e\u3057\u305f\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u968e\u4e57</h2><div class='card'><p>n \u306f 20 \u307e\u3067\u3067\u3059\uff0821! \u306f64bit\u6574\u6570\u306b\u53ce\u307e\u308a\u307e\u305b\u3093\uff09\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 <0 \"query\" mget >1 <1 \"n\" has ?303 10 >5 j308 <1 \"n\" mget num >5 <5 90 swp lt ?374 <5 0 eq ?374 lst >7 0 >8 1 >9 0 >10 <10 <5 lt ?330 j345 <7 <8 psh >7 <8 <9 + <9 >8 >9 <10 1 + >10 j325 <7 \", \" join >7 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1\u6570\u5217</h2><div class='card'><p>F(0) \u304b\u3089 F(\" psh <5 str txt psh \"-1) \u307e\u3067\uff1a</p><p class='num' style='font-size:19px'>\" psh <7 psh \"</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</h2><div class='card'><p>n \u306f 1 \u304b\u3089 90 \u306e\u9593\u3067\u304a\u9858\u3044\u3057\u307e\u3059\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 <0 \"query\" mget >1 <1 \"n\" has ?402 97 >5 j407 <1 \"n\" mget num >5 <5 2 lt ?504 1000000 <5 lt ?504 2 >8 0 >9 <8 <8 * <5 swp lt ?444 <5 dup <8 / <8 * - 0 eq ?441 <8 1 + >8 j419 <8 >9 j444 <9 0 eq ?483 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u7d20\u6570\u5224\u5b9a</h2><div class='card'><p class='num'>\" psh <5 str txt psh \" = \" psh <9 str txt psh \" \u00d7 \" psh <5 <9 / str txt psh \"</p><p>\u7d20\u6570\u3067\u306f\u3042\u308a\u307e\u305b\u3093\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u7d20\u6570\u5224\u5b9a</h2><div class='card'><p class='num'>\" psh <5 str txt psh \"</p><p>\u7d20\u6570\u3067\u3059\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u7d20\u6570\u5224\u5b9a</h2><div class='card'><p>n \u306f 2 \u4ee5\u4e0a 1,000,000 \u4ee5\u4e0b\u3067\u304a\u9858\u3044\u3057\u307e\u3059\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u30d9\u30f3\u30c1\u30de\u30fc\u30af \u2014 Blood \u3068\u306e\u76f4\u63a5\u5bfe\u6c7a</h2>\" psh \"<div class='card'><p><b>AI\u751f\u6210\uff08\u540c\u4e00\u30e2\u30c7\u30eb\u30fb\u540c\u4e008\u8ab2\u984c\u00d72\uff09</b></p><p>\u6210\u529f\u7387\uff1a\u5168\u5f62\u5f0f 16/16</p><p>\u751f\u6210\u30c8\u30fc\u30af\u30f3\uff1aNX-S <span class='num'>606</span> / Python 622 / Blood 1,152</p></div>\" psh \"<div class='card'><p><b>\u5b9f\u884c\u901f\u5ea6\uff08\u5270\u4f59\u30eb\u30fc\u30d7\u30fbns/\u547d\u4ee4\uff09</b></p><p>NX-S\uff08C\u5909\u63db\uff09<span class='num'>5.42</span> / Blood\uff08\u30cd\u30a4\u30c6\u30a3\u30d6\uff096.03 / NX-S\uff08JS\uff09296 / NX-S\uff08Python VM\uff0910,731</p></div>\" psh \"<div class='card'><p><b>\u30c6\u30ad\u30b9\u30c8\u751f\u6210\uff0830,000\u6587\u5b57\u306e\u69cb\u7bc9\u30fb\u00b5s\uff09</b></p><p>NX-S\uff08C\u5909\u63db\uff09<span class='num'>11.2</span> / Blood 12.0 \u2014 \u30a8\u30b9\u30b1\u30fc\u30d7\u89e3\u6790\u3068\u30ed\u30fc\u30d7\u69cb\u9020\u306e\u30d3\u30eb\u30c0\u30fc\u3067\u9006\u8ee2</p></div>\" psh \"<div class='card'><p><b>float\uff08sqrt 20\u4e07\u56de\u306e\u5408\u8a08\u30fbms\uff09</b></p><p>NX-S 0.86 / Blood 0.87 \u2014 \u4e92\u89d2</p></div>\" psh \"<div class='card'><p><b>\u5168\u9762\u5bfe\u6c7a\u30b9\u30b3\u30a2</b></p><p>\u52dd\u30619\uff08\u751f\u6210\u30c8\u30fc\u30af\u30f3\uff0f\u6574\u6570\uff0f\u30c6\u30ad\u30b9\u30c8\uff0f\u30b5\u30a4\u30ba\uff0f\u30d3\u30eb\u30c9\uff0f\u6b63\u898f\u8868\u73fe\uff0f\u4f8b\u5916\uff0f\u6a29\u9650\u5883\u754c\uff09\u30fb\u4e92\u89d22\uff08float\uff0fJSON\uff09\u30fb\u8ca0\u30510</p></div>\" psh \"<div class='card'><p><b>\u914d\u5e03\u3068\u30d3\u30eb\u30c9</b></p><p>\u30d0\u30a4\u30ca\u30ea\uff1aNX-S 16 KB / Blood 127 KB</p><p>\u30d3\u30eb\u30c9\u6642\u9593\uff1aNX-S 0.08\u79d2 / Blood 2.6\u79d2</p></div>\" psh \"<div class='card'><p><b>\u30c8\u30fc\u30af\u30f3\u52b9\u7387\uff08\u540c\u4e00\u30d7\u30ed\u30b0\u30e9\u30e0\uff09</b></p><p>NX-S \u306f Python \u6bd4 \u221218%\u3001\u65e7NX\u6bd4 \u221243%\uff08cl100k\uff0fQwen\u4e21\u30c8\u30fc\u30af\u30ca\u30a4\u30b6\u3067\u540c\u9806\u4f4d\uff09</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>About NX-S</h2>\" psh \"<div class='card'><p>NX-S \u306f\u3001\u3061\u3083\uff08dots\uff09\u304c2026\u5e749\u6708\u306b\u4f5c\u3063\u305f AI/Executor \u5411\u3051\u8a00\u8a9e CHA-X/PL \u3092\u571f\u53f0\u306b\u3001\u4eba\u9593\u306e\u53ef\u8aad\u6027\u3092\u6368\u3066\u3066 AI \u306e\u751f\u6210\u306b\u5168\u632f\u308a\u3057\u305f\u65b0\u3057\u3044\u751f\u6210\u9762\u3067\u3059\u3002</p></div>\" psh \"<div class='card'><p><b>\u8a2d\u8a08\u306e\u67f1</b></p><p>\u30fb\u66f8\u304d\u65b9\u306f1\u901a\u308a\u3060\u3051\uff08canonical\uff09\u2014 \u8ff7\u3046\u4f59\u5730\u3092\u6587\u6cd5\u304b\u3089\u6d88\u3059</p><p>\u30fb\u30b9\u30bf\u30c3\u30af\u5f0f\u3067\u30c8\u30fc\u30af\u30f3\u3092\u6700\u5c0f\u5316 \u2014 \u30ec\u30b8\u30b9\u30bf\u756a\u5730\u3092\u66f8\u304b\u306a\u3044</p><p>\u30fb\u30c1\u30a7\u30c3\u30af\u30b5\u30e0\u4ed8\u304d \u2014 \u58ca\u308c\u305f\u751f\u6210\u306f\u5b9f\u884c\u524d\u306b\u843d\u3061\u308b</p><p>\u30fb\u6a29\u9650\u306f capability \u5883\u754c\u3067 fail-closed \u2014 \u8a31\u53ef\u3055\u308c\u305f\u64cd\u4f5c\u3057\u304b\u547c\u3079\u306a\u3044</p><p>\u30fbTEXT\u578b\u3067\u6587\u5b57\u5217\u3092\u9694\u96e2 \u2014 \u5165\u529b\u306f\u30a8\u30b9\u30b1\u30fc\u30d7\u306a\u3057\u306bHTML\u3078\u6df7\u3056\u3089\u306a\u3044</p></div>\" psh \"<div class='card'><p><b>\u5b9f\u884c\u306e\u9053\u306f3\u3064</b></p><p>\u53c2\u7167VM\uff08Python\uff09\uff0f JS\u30e9\u30f3\u30bf\u30a4\u30e0\uff08\u3053\u306e\u30b5\u30a4\u30c8\uff09\uff0f C\u5909\u63db\uff08\u30cd\u30a4\u30c6\u30a3\u30d6\uff09\u3002\u540c\u3058\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u5168\u90e8\u3067\u52d5\u304d\u307e\u3059\u3002C\u5909\u63db\u306f\u578b\u4ed8\u304d\u30b3\u30fc\u30c9\u751f\u6210\u30fb\u30a8\u30b9\u30b1\u30fc\u30d7\u89e3\u6790\u30fb\u30ed\u30fc\u30d7\u69cb\u9020\u30d3\u30eb\u30c0\u30fc\u3067\u3001\u30c6\u30ad\u30b9\u30c8\u751f\u6210\u3067\u3082\u30cd\u30a4\u30c6\u30a3\u30d6\u8a00\u8a9e\u3092\u4e0a\u56de\u308a\u307e\u3059\u3002</p></div>\" psh \"<p><a href='/'>Home\u3078\u623b\u308b</a></p>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<div class='hero'><div class='logo' style='font-size:44px'>NX HARRIER</div><p class='tag'>\u7591\u4f3c3D\u30b7\u30e5\u30fc\u30c6\u30a3\u30f3\u30b0\u3002\u30b2\u30fc\u30e0\u30ed\u30b8\u30c3\u30af\u306e\u5168\u3066\uff08\u6575\u30fb\u5f3e\u30fb\u5f53\u305f\u308a\u5224\u5b9a\u30fb\u30b9\u30b3\u30a2\u30fb\u51fa\u73fe\u7ba1\u7406\uff09\u3092 NX-S \u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u6bce\u30d5\u30ec\u30fc\u30e0\u8a08\u7b97\u3057\u3001JS\u306f\u63cf\u753b\u3068\u5165\u529b\u3060\u3051\u3092\u62c5\u3044\u307e\u3059\u3002</p></div><canvas id='cv' width='960' height='540' style='width:100%;background:rgb(11,6,32);border:1px solid rgb(30,41,59);border-radius:12px;touch-action:none'></canvas><p class='sub'>\u64cd\u4f5c\uff1a \u77e2\u5370\u30ad\u30fc\u3067\u79fb\u52d5 / Space \u304b Z \u3067\u30b7\u30e7\u30c3\u30c8 / Enter \u3067\u30b9\u30bf\u30fc\u30c8\u3002\u30b9\u30de\u30db\u30fb\u30bf\u30d6\u30ec\u30c3\u30c8\u306f\u30c9\u30e9\u30c3\u30b0\u3067\u79fb\u52d5\uff0b\u81ea\u52d5\u30b7\u30e7\u30c3\u30c8\u3001\u30bf\u30c3\u30d7\u3067\u30b9\u30bf\u30fc\u30c8\u3002</p><script type='text/plain' id='gsrc'>\" psh \"s1 7 20 cap0 val >0 <0 0 get >1 <0 1 get >2 <1 12 0 lset drp <1 4 <1 4 get 1 + lset drp lst >3 <1 <3 cl21.2 drp <1 8 get 0 eq ?46 <1 8 get 1 eq ?326 j339 <1 <3 cl22.2 drp <3 78 310 110 54 10 cl8.6 drp <3 88 344 110 54 10 cl8.6 drp <3 32 378 110 54 10 cl8.6 drp <3 72 412 110 54 10 cl8.6 drp <3 65 446 110 54 10 cl8.6 drp <3 82 480 110 54 10 cl8.6 drp <3 82 514 110 54 10 cl8.6 drp <3 73 548 110 54 10 cl8.6 drp <3 69 582 110 54 10 cl8.6 drp <3 82 616 110 54 10 cl8.6 drp <3 77 428 196 20 9 cl8.6 drp <3 79 442 196 20 9 cl8.6 drp <3 68 456 196 20 9 cl8.6 drp <3 69 470 196 20 9 cl8.6 drp <3 82 484 196 20 9 cl8.6 drp <3 78 498 196 20 9 cl8.6 drp <3 72 404 356 15 6 cl8.6 drp <3 73 415 356 15 6 cl8.6 drp <3 <1 15 get 448 356 15 6 cl9.6 drp <1 5 <1 5 get 3 + 980 mod lset drp <2 32 band 0 ne ?222 j226 <1 cl20.1 drp j577 <1 4 get 40 / 2 mod 0 eq ?237 j577 <3 80 414 300 18 1 cl8.6 drp <3 82 426 300 18 1 cl8.6 drp <3 69 438 300 18 1 cl8.6 drp <3 83 450 300 18 1 cl8.6 drp <3 83 462 300 18 1 cl8.6 drp <3 32 474 300 18 1 cl8.6 drp <3 69 486 300 18 1 cl8.6 drp <3 78 498 300 18 1 cl8.6 drp <3 84 510 300 18 1 cl8.6 drp <3 69 522 300 18 1 cl8.6 drp <3 82 534 300 18 1 cl8.6 drp j577 <1 <2 cl23.2 drp <1 <3 cl22.2 drp <1 <3 cl24.2 drp j577 <1 <3 cl22.2 drp <3 71 354 140 44 15 cl8.6 drp <3 65 382 140 44 15 cl8.6 drp <3 77 410 140 44 15 cl8.6 drp <3 69 438 140 44 15 cl8.6 drp <3 32 466 140 44 15 cl8.6 drp <3 79 494 140 44 15 cl8.6 drp <3 86 522 140 44 15 cl8.6 drp <3 69 550 140 44 15 cl8.6 drp <3 82 578 140 44 15 cl8.6 drp <3 83 368 226 18 1 cl8.6 drp <3 67 380 226 18 1 cl8.6 drp <3 79 392 226 18 1 cl8.6 drp <3 82 404 226 18 1 cl8.6 drp <3 69 416 226 18 1 cl8.6 drp <3 <1 3 get 480 226 18 1 cl9.6 drp <2 32 band 0 ne ?472 j478 <1 8 0 lset drp j577 <1 4 get 40 / 2 mod 0 eq ?489 j577 <3 80 414 300 18 1 cl8.6 drp <3 82 426 300 18 1 cl8.6 drp <3 69 438 300 18 1 cl8.6 drp <3 83 450 300 18 1 cl8.6 drp <3 83 462 300 18 1 cl8.6 drp <3 32 474 300 18 1 cl8.6 drp <3 69 486 300 18 1 cl8.6 drp <3 78 498 300 18 1 cl8.6 drp <3 84 510 300 18 1 cl8.6 drp <3 69 522 300 18 1 cl8.6 drp <3 82 534 300 18 1 cl8.6 drp <3 ret fn1.1 >10 <10 10 get dup 0 eq ?9 j11 drp 12345 cl13.1 dup >11 <10 10 <11 lset drp <11 ret fn2.1 80 + 24000 swp / ret fn3.2 >11 >10 <10 <11 * 10000 / 480 + ret fn4.2 >11 >10 205 330 <11 * 300 / + <10 <11 * 10000 / - ret fn5.6 >15 >14 >13 >12 >11 >10 <10 1 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret fn6.5 >15 >14 >13 >12 >11 <11 2 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret fn7.7 >15 >14 >13 >12 >11 >10 >9 <9 3 psh <10 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret fn8.6 >15 >14 >13 >12 >11 >10 <10 4 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret fn9.6 >15 >14 >13 >12 >11 >10 0 >8 100000 >7 <12 >6 0 <7 lt ?17 j61 <11 <7 / 10 mod >9 0 <9 lt ?36 <8 1 eq ?36 <7 1 eq ?36 j56 1 >8 <10 <9 48 + <6 <13 <14 <15 cl8.6 drp <6 <14 6 * 10 / + >6 <7 10 / >7 j12 0 ret fn20.1 >10 0 >11 <11 320 lt ?8 j18 <10 <11 0 lset drp <11 1 + >11 j3 <10 1 2500 lset drp <10 2 3 lset drp <10 8 1 lset drp <10 9 12 lset drp <10 10 get >11 <11 0 eq ?47 j49 987654321 >11 <10 10 <11 lset drp 0 ret fn21.2 >11 >10 <11 0 0 960 540 0 cl5.6 drp <11 0 0 960 120 3 cl5.6 drp <11 0 120 960 62 4 cl5.6 drp <11 0 196 960 9 9 cl5.6 drp 0 >12 <12 30 lt ?41 j80 <12 373 * 960 mod >13 <12 197 * 180 mod 6 + >14 <12 <10 4 get 20 / + 5 mod 0 eq ?75 <11 <13 <14 3 3 1 cl5.6 drp <12 1 + >12 j36 <11 480 200 92 9 cl6.5 drp <11 388 176 184 5 3 cl5.6 drp <11 388 189 184 6 4 cl5.6 drp <11 388 202 184 8 4 cl5.6 drp 0 >12 <12 6 lt ?118 j147 <12 170 * 30 - >13 <12 53 * 34 mod 16 + >14 <11 <13 205 <14 - 200 <14 2 cl5.6 drp <12 1 + >12 j113 <11 0 205 960 335 5 cl5.6 drp -12000 >12 <12 12000 le ?162 j184 <12 22 cl3.2 >13 <12 272 cl3.2 >14 <11 <13 229 <14 504 6 2 cl7.7 drp <12 3000 + >12 j157 0 >12 <12 7 lt ?191 j236 <12 140 * <10 5 get + 980 mod >13 990 <13 - >13 <13 cl2.1 >14 0 <14 cl4.2 >15 13000 <14 * 10000 / >13 <11 480 <13 - <15 480 <13 + <15 6 2 cl7.7 drp <12 1 + >12 j186 0 ret fn22.2 >11 >10 0 >12 <12 14 lt ?9 j183 <12 8 * 32 + >13 <10 <13 get 0 eq ?178 <10 <13 4 + get cl2.1 >14 <10 <13 2 + get <14 cl3.2 >15 <10 <13 3 + get <14 cl4.2 >8 90 <14 * 100 / >9 <9 3 lt ?55 j57 3 >9 <10 <13 1 + get >7 <7 1 eq ?80 <7 2 eq ?97 <7 5 eq ?114 <7 3 eq ?131 j163 <11 <15 <8 <9 7 cl6.5 drp <11 <15 <8 <9 2 / 8 cl6.5 drp j178 <11 <15 <8 <9 9 cl6.5 drp <11 <15 <8 <9 2 / 15 cl6.5 drp j178 <11 <15 <8 <9 10 cl6.5 drp <11 <15 <8 <9 2 / 8 cl6.5 drp j178 <11 <15 <9 5 / - <8 <9 - <9 5 / 2 * <9 11 cl5.6 drp <11 <15 <8 <9 - <9 4 * 5 / 12 cl6.5 drp j178 <11 <15 <8 <9 3 / - <9 3 * 4 / 13 cl6.5 drp <12 1 + >12 j4 0 >12 <12 10 lt ?190 j244 <12 4 * 208 + >13 <10 <13 get 0 eq ?239 <10 <13 3 + get cl2.1 >14 <10 <13 1 + get <14 cl3.2 >15 <10 <13 2 + get <14 cl4.2 >8 <11 <15 <8 9 8 cl6.5 drp <11 <15 <8 5 7 cl6.5 drp <12 1 + >12 j185 0 >12 <12 10 lt ?251 j298 <12 4 * 160 + >13 <10 <13 get 0 eq ?293 <10 <13 3 + get cl2.1 >14 <10 <13 1 + get <14 cl3.2 >15 <10 <13 2 + get <14 cl4.2 >8 <11 <15 <8 3 14 cl6.5 drp <12 1 + >12 j246 0 >12 <12 12 lt ?305 j342 <12 5 * 256 + >13 <10 <13 get 0 eq ?337 <11 <10 <13 1 + get <10 <13 2 + get 5 5 <10 <13 4 + get cl5.6 drp <12 1 + >12 j300 <10 8 get 2 eq ?422 0 <10 7 get lt ?355 j363 <10 4 get 4 mod 2 lt ?422 218 >14 <10 0 get <14 cl3.2 >15 <10 1 get <14 cl4.2 >8 <11 <15 <8 26 + 7 <10 4 get 3 mod 2 * + 9 cl6.5 drp <11 <15 34 - <8 2 + 68 8 7 cl5.6 drp <11 <15 <8 20 10 cl6.5 drp <11 <15 <8 6 - 8 1 cl6.5 drp 0 ret fn25.1 >10 0 <10 7 get lt ?61 <10 2 <10 2 get 1 - lset drp <10 7 100 lset drp <10 12 3 lset drp <10 16 10 lset drp <10 2 get 0 lt ?38 j61 <10 8 2 lset drp <10 12 4 lset drp <10 3 get <10 15 get cl11.2 >11 <10 15 <11 lset drp 0 ret fn26.4 >13 >12 >11 >10 <13 cl2.1 >14 <11 <14 cl3.2 >15 <12 <14 cl4.2 >8 0 >7 <7 6 lt ?22 j108 0 >6 <6 12 lt ?29 j103 <6 5 * 256 + >9 <10 <9 get 0 eq ?47 j42 <6 1 + >6 j24 <10 <9 1 lset drp <10 <9 1 + <15 <10 cl1.1 41 mod 20 - + lset drp <10 <9 2 + <8 <10 cl1.1 41 mod 20 - + lset drp <10 <9 3 + <10 cl1.1 10 mod 14 + lset drp <10 <9 4 + <7 3 mod 7 + lset drp <7 1 + >7 j17 0 ret fn23.2 >11 >10 <10 5 <10 5 get 9 + 980 mod lset drp 0 <10 6 get lt ?20 j29 <10 6 <10 6 get 1 - lset drp 0 <10 7 get lt ?36 j45 <10 7 <10 7 get 1 - lset drp 0 <10 16 get lt ?52 j61 <10 16 <10 16 get 1 - lset drp <11 1 band 0 ne ?68 j77 <10 0 <10 0 get 260 - lset drp <11 2 band 0 ne ?84 j93 <10 0 <10 0 get 260 + lset drp <10 0 <10 0 get -9200 9200 cl12.3 lset drp <11 4 band 0 ne ?110 j119 <10 1 <10 1 get 200 + lset drp <11 8 band 0 ne ?126 j135 <10 1 <10 1 get 200 - lset drp <10 1 <10 1 get 0 6800 cl12.3 lset drp <11 16 band 0 ne ?152 j224 <10 6 get 0 eq ?159 j224 0 >12 <12 10 lt ?166 j224 <12 4 * 160 + >13 <10 <13 get 0 eq ?184 j179 <12 1 + >12 j161 <10 <13 1 lset drp <10 <13 1 + <10 0 get lset drp <10 <13 2 + <10 1 get lset drp <10 <13 3 + 50 lset drp <10 6 6 lset drp <10 12 1 lset drp <10 9 <10 9 get 1 - lset drp <10 9 get 0 le ?240 j487 0 >12 <12 14 lt ?247 j469 <12 8 * 32 + >13 <10 <13 get 0 eq ?265 j260 <12 1 + >12 j242 <10 cl1.1 100 mod >14 <14 35 lt ?287 <14 55 lt ?290 <14 70 lt ?293 <14 85 lt ?296 j299 1 >15 j301 2 >15 j301 5 >15 j301 3 >15 j301 4 >15 <10 <13 1 lset drp <10 <13 1 + <15 lset drp <10 <13 2 + <10 cl1.1 17000 mod 8500 - lset drp <10 <13 4 + 1000 lset drp <10 <13 6 + <10 cl1.1 60 mod 40 + lset drp <15 1 eq ?357 <15 2 eq ?389 <15 5 eq ?416 j448 <10 <13 3 + <10 cl1.1 4200 mod 1800 + lset drp <10 <13 5 + 1 lset drp <10 <13 7 + <10 cl1.1 90 mod 45 - lset drp j469 <10 <13 3 + <10 cl1.1 3800 mod 1200 + lset drp <10 <13 5 + 1 lset drp <10 <13 7 + 0 lset drp j469 <10 <13 3 + <10 cl1.1 4000 mod 2000 + lset drp <10 <13 5 + 2 lset drp <10 <13 7 + <10 cl1.1 90 mod 45 - lset drp j469 <10 <13 3 + 0 lset drp <10 <13 5 + 999 lset drp <10 <13 7 + 0 lset drp <10 9 44 <10 13 get 3 * - 16 cl11.2 <10 cl1.1 10 mod + lset drp 0 >12 <12 14 lt ?494 j927 <12 8 * 32 + >13 <10 <13 get 0 eq ?922 <10 <13 1 + get >7 <7 1 eq ?525 <7 2 eq ?532 <7 5 eq ?539 j546 5 <10 13 get + >14 j548 11 <10 13 get + >14 j548 7 <10 13 get + >14 j548 9 >14 <10 <13 4 + <10 <13 4 + get <14 - lset drp <10 <13 4 + get 8 lt ?570 j576 <10 <13 0 lset drp j922 <7 1 eq ?589 <7 5 eq ?589 <7 2 eq ?652 j690 <10 <13 2 + <10 <13 2 + get <10 <13 7 + get + lset drp 8800 <10 <13 2 + get lt ?615 j629 <10 <13 7 + 0 <10 <13 7 + get - lset drp j690 <10 <13 2 + get -8800 lt ?638 j690 <10 <13 7 + 0 <10 <13 7 + get - lset drp j690 <10 <13 2 + get <10 0 get lt ?663 j677 <10 <13 2 + <10 <13 2 + get 14 + lset drp j690 <10 <13 2 + <10 <13 2 + get 14 - lset drp <7 5 eq ?695 j725 <10 <13 6 + <10 <13 6 + get 1 + lset drp <10 <13 3 + <10 <13 6 + get 29 * 3600 mod 1200 + lset drp <7 1 eq ?734 <7 2 eq ?734 j859 <10 <13 6 + <10 <13 6 + get 1 - lset drp <10 <13 6 + get 0 le ?756 j859 150 <10 <13 4 + get lt ?765 j859 <10 <13 4 + get 850 lt ?774 j859 0 >6 <6 10 lt ?781 j839 <6 4 * 208 + >9 <10 <9 get 0 eq ?799 j794 <6 1 + >6 j776 <10 <9 1 lset drp <10 <9 1 + <10 <13 2 + get lset drp <10 <9 2 + <10 <13 3 + get lset drp <10 <9 3 + <10 <13 4 + get 15 - lset drp <10 <13 6 + <10 cl1.1 80 mod 90 + <10 13 get 4 * - 40 cl11.2 lset drp <10 <13 4 + get 48 lt ?868 j922 <10 <13 2 + get <10 0 get - cl14.1 1150 lt ?882 j922 <10 <13 3 + get <10 1 get - cl14.1 1150 lt ?896 j922 <10 <13 0 lset drp <10 <10 <13 2 + get <10 <13 3 + get <10 <13 4 + get cl26.4 drp <10 cl25.1 drp <12 1 + >12 j489 0 >12 <12 10 lt ?934 j1160 <12 4 * 160 + >13 <10 <13 get 0 eq ?1155 <10 <13 3 + <10 <13 3 + get 30 + lset drp 1000 <10 <13 3 + get lt ?968 j974 <10 <13 0 lset drp j1155 0 >6 <6 14 lt ?981 j1155 <6 8 * 32 + >9 <10 <9 get 0 eq ?1150 <10 <9 1 + get >7 <7 3 eq ?1150 <7 4 eq ?1150 <10 <13 3 + get <10 <9 4 + get - cl14.1 36 lt ?1023 j1150 <10 <13 1 + get <10 <9 2 + get - cl14.1 1050 lt ?1039 j1150 <10 <13 2 + get <10 <9 3 + get - cl14.1 1050 lt ?1055 j1150 <7 5 eq ?1060 j1063 200 >5 j1065 100 >5 <10 <9 5 + <10 <9 5 + get 1 - lset drp <10 <13 0 lset drp <10 <9 5 + get 0 le ?1092 j1155 <10 <9 0 lset drp <10 3 <10 3 get <5 + lset drp <10 14 <10 14 get 1 + lset drp <10 13 <10 14 get 20 / 8 cl10.2 lset drp <10 12 2 lset drp <10 <10 <9 2 + get <10 <9 3 + get <10 <9 4 + get cl26.4 drp j1155 <6 1 + >6 j976 <12 1 + >12 j929 0 >12 <12 10 lt ?1167 j1251 <12 4 * 208 + >13 <10 <13 get 0 eq ?1246 <10 <13 3 + <10 <13 3 + get 16 - lset drp <10 <13 3 + get 5 lt ?1241 j1201 <10 <13 3 + get 45 le ?1210 j1246 <10 <13 1 + get <10 0 get - cl14.1 1000 lt ?1224 j1246 <10 <13 2 + get <10 1 get - cl14.1 1000 lt ?1238 j1246 <10 cl25.1 drp <10 <13 0 lset drp <12 1 + >12 j1162 0 >12 <12 12 lt ?1258 j1335 <12 5 * 256 + >13 <10 <13 get 0 eq ?1330 <10 <13 3 + <10 <13 3 + get 1 - lset drp <10 <13 3 + get 0 le ?1292 j1298 <10 <13 0 lset drp j1330 <10 <13 2 + <10 <13 2 + get 3 + lset drp <10 <13 1 + <10 <13 1 + get <12 3 mod 1 - 2 * + lset drp <12 1 + >12 j1253 0 ret fn24.2 >11 >10 <11 83 16 8 15 1 cl8.6 drp <11 67 27 8 15 1 cl8.6 drp <11 79 38 8 15 1 cl8.6 drp <11 82 49 8 15 1 cl8.6 drp <11 69 60 8 15 1 cl8.6 drp <11 <10 3 get 130 8 15 1 cl9.6 drp <11 72 664 8 15 6 cl8.6 drp <11 73 675 8 15 6 cl8.6 drp <11 <10 15 get 706 8 15 6 cl9.6 drp <11 87 404 8 15 9 cl8.6 drp <11 65 415 8 15 9 cl8.6 drp <11 86 426 8 15 9 cl8.6 drp <11 69 437 8 15 9 cl8.6 drp <11 <10 13 get 49 + 462 8 15 9 cl8.6 drp 0 >12 <12 <10 2 get lt ?131 j149 <12 26 * 30 + >13 <11 <13 516 8 10 cl6.5 drp <12 1 + >12 j124 0 ret fn10.2 >6 dup <6 lt ?7 <6 ret ret fn11.2 >6 dup <6 swp lt ?8 <6 ret ret fn12.3 >7 cl11.2 <7 cl10.2 ret fn13.1 48271 * 2147483647 mod ret fn14.1 dup 0 lt ?5 j8 0 swp - ret fn15.2 >9 >8 <9 0 ne ?8 <8 ret <8 <9 mod >10 <9 >8 <10 >9 j2 fn16.2 >9 >8 1 >10 <9 0 le ?17 <10 <8 * >10 <9 1 - >9 j4 <10 ret#ce\" psh \"</script><script type='module'>import { runProgram } from 'https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs';const SRC = document.getElementById('gsrc').textContent.trim();const cv = document.getElementById('cv');const ctx = cv.getContext('2d');const PAL = ['#0b0620','#ffffff','#241243','#1a0533','#3d0a54','#12082e','#22d3ee','#ff2e88','#5b1049','#ff8c1a','#19f0ff','#7a4a21','#22c55e','#9ca3af','#facc15','#ef4444'];const state = new Array(320).fill(0);state[10] = (Date.now() % 2147483646) + 1;state[15] = parseInt(localStorage.getItem('nxharrier_best') || '0', 10) || 0;let keys = 0, touchBits = 0, frame = 0, best = state[15];const KEYMAP = { ArrowLeft: 1, ArrowRight: 2, ArrowUp: 4, ArrowDown: 8, Space: 16, KeyZ: 16, Enter: 32 };addEventListener('keydown', e => { const b = KEYMAP[e.code]; if (b) { keys |= b; e.preventDefault(); } });addEventListener('keyup', e => { const b = KEYMAP[e.code]; if (b) keys &= ~b; });function playerScreen() { const p = 218; return [480 + state[0] * p / 10000, 205 + 330 * p / 300 - state[1] * p / 10000]; }function touchPos(t) { const r = cv.getBoundingClientRect(); return [(t.clientX - r.left) * 960 / r.width, (t.clientY - r.top) * 540 / r.height]; }cv.addEventListener('touchstart', e => { e.preventDefault(); touchBits = 48; }, { passive: false });cv.addEventListener('touchmove', e => { e.preventDefault(); const pos = touchPos(e.changedTouches[0]); const ps = playerScreen(); let b = 16; if (pos[0] < ps[0] - 24) b |= 1; if (pos[0] > ps[0] + 24) b |= 2; if (pos[1] < ps[1] - 24) b |= 4; if (pos[1] > ps[1] + 24) b |= 8; touchBits = b; }, { passive: false });cv.addEventListener('touchend', e => { e.preventDefault(); touchBits = 0; }, { passive: false });const cap = (ns, act) => { if (ns === 7 && act === 20) return { __result: true, value: [state, keys | touchBits, frame], code: 0, confidence: 255, delta: {} }; throw new Error('cap'); };let AC = null;function beep(f, t, type, g) { if (!AC) return; const o = AC.createOscillator(); const gn = AC.createGain(); o.type = type; o.frequency.value = f; gn.gain.setValueAtTime(g, AC.currentTime); gn.gain.exponentialRampToValueAtTime(0.001, AC.currentTime + t); o.connect(gn); gn.connect(AC.destination); o.start(); o.stop(AC.currentTime + t); }function sfx(code) { if (!code) return; if (!AC) { try { AC = new (window.AudioContext || window.webkitAudioContext)(); } catch (err) { } } if (!AC) return; if (code === 1) beep(880, 0.08, 'square', 0.05); else if (code === 2) beep(160, 0.25, 'sawtooth', 0.12); else if (code === 3) beep(90, 0.4, 'sawtooth', 0.15); else if (code === 4) { beep(220, 0.7, 'triangle', 0.15); setTimeout(() => beep(110, 0.9, 'triangle', 0.15), 150); } }function render(d) { ctx.save(); if (state[16] > 0) ctx.translate((Math.random() * 10 - 5) | 0, (Math.random() * 10 - 5) | 0); let i = 0; while (i < d.length) { const op = d[i++]; if (op === 1) { ctx.fillStyle = PAL[d[i + 4]]; ctx.fillRect(d[i], d[i + 1], d[i + 2], d[i + 3]); i += 5; } else if (op === 2) { ctx.fillStyle = PAL[d[i + 3]]; ctx.beginPath(); ctx.arc(d[i], d[i + 1], d[i + 2], 0, 6.2832); ctx.fill(); i += 4; } else if (op === 3) { ctx.strokeStyle = PAL[d[i + 4]]; ctx.lineWidth = d[i + 5]; ctx.beginPath(); ctx.moveTo(d[i], d[i + 1]); ctx.lineTo(d[i + 2], d[i + 3]); ctx.stroke(); i += 6; } else if (op === 4) { ctx.fillStyle = PAL[d[i + 4]]; ctx.font = 'bold ' + d[i + 3] + 'px monospace'; ctx.fillText(String.fromCharCode(d[i]), d[i + 1], d[i + 2] + d[i + 3]); i += 5; } else break; } ctx.restore(); }let last = 0, acc = 0;function loop(ts) { requestAnimationFrame(loop); if (!last) last = ts; acc += ts - last; last = ts; if (acc < 33) return; acc = 0; frame++; let draw = []; try { draw = runProgram(SRC, { cap, maxSteps: 200000 }); } catch (err) { draw = []; } render(draw); sfx(state[12]); if (state[15] !== best) { best = state[15]; try { localStorage.setItem('nxharrier_best', String(best)); } catch (err) { } } }requestAnimationFrame(loop);</script>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 <0 \"query\" mget >2 <2 \"s\" has ?603 0 >5 j608 <2 \"s\" mget num >5 <2 \"m\" has ?613 j686 <2 \"m\" mget num >6 <6 8 swp lt ?686 <5 cl5.1 0 eq ?629 j686 <5 <6 cl3.2 0 eq ?636 j686 <5 <6 1 cl4.3 >5 <5 cl5.1 1 eq ?666 <5 cl7.1 ?676 <5 cl6.1 >6 <5 <6 2 cl4.3 >5 <5 cl5.1 2 eq ?671 <5 cl7.1 ?676 j681 \"\u3042\u306a\u305f\u306e\u52dd\u3061\uff01\" >9 0 >8 j701 \"CPU\u306e\u52dd\u3061\" >9 0 >8 j701 \"\u5f15\u304d\u5206\u3051\" >9 0 >8 j701 \"\u3042\u306a\u305f\u306e\u756a\u3067\u3059\" >9 1 >8 j701 <5 cl5.1 >7 <7 1 eq ?666 <7 2 eq ?671 <5 cl7.1 ?676 j681 200 >4 lst >12 0 >10 <10 9 lt ?712 j771 <5 <10 cl3.2 >11 <11 1 eq ?731 <11 2 eq ?736 <8 ?741 <12 \"<div class='cell'>\u00b7</div>\" psh >12 j766 <12 \"<div class='cell x'>X</div>\" psh >12 j766 <12 \"<div class='cell o'>O</div>\" psh >12 j766 <12 \"<a class='cell' href='/game?s=\" <5 str txt cat \"&m=\" cat <10 str txt cat \"'>\" cat <10 1 + str txt cat \"</a>\" cat psh >12 j766 <10 1 + >10 j707 <12 \"\" join >13 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u4e09\u76ee\u4e26\u3079</h2><div class='card'><p>\" psh <9 psh \"</p><div class='board'>\" psh <13 psh \"</div><p class='sub'>\u7a7a\u304d\u30de\u30b9\u306e\u6570\u5b57\u3092\u9078\u3076\u3068\u3001\u305d\u3053\u306b X \u3092\u7f6e\u3044\u3066 CPU \u304c\u5fdc\u624b\u3057\u307e\u3059\u3002\u76e4\u9762\u306e\u72b6\u614b\u306f URL \u306e\u4e2d\u306e\u6570\u5b57\u3072\u3068\u3064\uff083\u9032\u6570\uff09\u3067\u8868\u3055\u308c\u3066\u3044\u307e\u3059\u3002</p><p><a href='/game'>\u6700\u521d\u304b\u3089</a> \uff0f <a href='/'>Home\u3078\u623b\u308b</a></p></div>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 <0 \"query\" mget >2 <2 \"room\" has ?819 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u6570\u5f53\u3066\u30b2\u30fc\u30e0</h2><div class='card'><p>\u90e8\u5c4b\u756a\u53f7\u3092\u6c7a\u3081\u3066\u304f\u3060\u3055\u3044\u3002\u305d\u306e\u90e8\u5c4b\u3067\u306f AI \u304c 1\u301c100 \u306e\u6570\u30921\u3064\u601d\u3044\u6d6e\u304b\u3079\u3066\u3044\u307e\u3059\u3002\u7b54\u3048\u306f\u90e8\u5c4b\u756a\u53f7\u304b\u3089\u6c7a\u307e\u308b\u306e\u3067\u3001\u9014\u4e2d\u3067\u5909\u308f\u308b\u3053\u3068\u306f\u3042\u308a\u307e\u305b\u3093\u3002</p><form action='/guess'><input name='room' inputmode='numeric' placeholder='\u90e8\u5c4b\u756a\u53f7'><button>\u5165\u5ba4</button></form></div>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 <2 \"room\" mget num >5 <5 cl8.1 >6 <2 \"g\" has ?838 200 >4 0 >8 \"\u6570\u3092\u601d\u3044\u6d6e\u304b\u3079\u307e\u3057\u305f\u30021\u301c100 \u306e\u4e88\u60f3\u3092\u3069\u3046\u305e\" >9 j900 <2 \"g\" mget num >7 <2 \"t\" has ?850 0 >8 j855 <2 \"t\" mget num >8 <8 1 + >8 <7 <6 eq ?877 <7 <6 lt ?872 \"\u3082\u3063\u3068\u5c0f\u3055\u3044\u6570\u3067\u3059\" >9 200 >4 j900 \"\u3082\u3063\u3068\u5927\u304d\u3044\u6570\u3067\u3059\" >9 200 >4 j900 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u6570\u5f53\u3066\u30b2\u30fc\u30e0</h2><div class='card'><p>\u6b63\u89e3\uff01 \u7b54\u3048\u306f \" psh <6 psh \" \u3067\u3057\u305f\u3002</p><p>\" psh <8 psh \" \u56de\u3067\u5f53\u3066\u307e\u3057\u305f\u3002</p><p><a href='/guess'>\u5225\u306e\u90e8\u5c4b\u3067\u904a\u3076</a> \uff0f <a href='/'>Home\u3078\u623b\u308b</a></p></div>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e</title><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>\u30cf\u30ea\u30a2\u30fc</a><a href='/game'>\u4e09\u76ee\u4e26\u3079</a><a href='/guess'>\u6570\u5f53\u3066</a><a href='/omikuji'>\u304a\u307f\u304f\u3058</a><a href='/fact'>\u968e\u4e57</a><a href='/fib'>\u30d5\u30a3\u30dc\u30ca\u30c3\u30c1</a><a href='/prime'>\u7d20\u6570\u5224\u5b9a</a><a href='/bench'>\u30d9\u30f3\u30c1</a><a href='/about'>About</a></nav>\" psh \"<h2>\u6570\u5f53\u3066\u30b2\u30fc\u30e0</h2><div class='card'><p>\u90e8\u5c4b \" psh <5 psh \" \u2014 \" psh <9 psh \"</p><p>\u4e88\u60f3\u56de\u6570: \" psh <8 psh \"</p><form action='/guess'><input type='hidden' name='room' value='\" psh <5 psh \"'><input type='hidden' name='t' value='\" psh <8 psh \"'><input name='g' inputmode='numeric' placeholder='1\u301c100'><button>\u4e88\u60f3\u3059\u308b</button></form><p><a href='/guess'>\u90e8\u5c4b\u3092\u5909\u3048\u308b</a> \uff0f <a href='/'>Home\u3078\u623b\u308b</a></p></div>\" psh \"<footer>\u3053\u306e\u30da\u30fc\u30b8\u306eHTML\u306f\u3001NX-S\u30d7\u30ed\u30b0\u30e9\u30e0\u304c\u30ea\u30af\u30a8\u30b9\u30c8\u3054\u3068\u306b\u751f\u6210\u3057\u3066\u3044\u307e\u3059\u3002Powered by NX-S / CHA-X \u2014 AI\u304c\u66f8\u304f\u305f\u3081\u306e\u8a00\u8a9e\u3002</footer></div></body></html>\" psh \"\" join >3 j933 map \"status\" <4 set \"body\" <3 set ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret fn2.1 >5 1 <5 0 eq ?13 3 * <5 1 - >5 j2 ret fn3.2 >6 >5 <6 0 eq ?15 <5 3 / >5 <6 1 - >6 j2 <5 3 mod ret fn4.3 >9 >6 >5 <5 <6 cl3.2 <9 swp - <6 cl2.1 * <5 + ret fn5.1 >5 lst 0 psh 1 psh 2 psh 3 psh 4 psh 5 psh 6 psh 7 psh 8 psh 0 psh 3 psh 6 psh 1 psh 4 psh 7 psh 2 psh 5 psh 8 psh 0 psh 4 psh 8 psh 2 psh 4 psh 6 psh >10 0 >11 <11 8 lt ?59 0 ret <11 3 * >12 <10 <12 get >13 <10 <12 1 + get >14 <10 <12 2 + get >15 <5 <13 cl3.2 >6 <6 0 eq ?107 <5 <14 cl3.2 >7 <6 <7 eq ?96 j107 <5 <15 cl3.2 >7 <6 <7 eq ?105 j107 <6 ret <11 1 + >11 j53 fn6.1 >5 0 >11 <11 9 lt ?8 j31 <5 <11 cl3.2 0 eq ?15 j26 <5 <11 2 cl4.3 >12 <12 cl5.1 2 eq ?89 j26 <11 1 + >11 j3 0 >11 <11 9 lt ?38 j61 <5 <11 cl3.2 0 eq ?45 j56 <5 <11 1 cl4.3 >12 <12 cl5.1 1 eq ?89 j56 <11 1 + >11 j33 <5 4 cl3.2 0 eq ?68 j70 4 ret 0 >11 <11 9 lt ?78 99 ret <5 <11 cl3.2 0 eq ?89 <11 1 + >11 j72 <11 ret fn8.1 911 * 3571 + 1000003 mod 100 mod 1 + ret fn7.1 >5 0 >11 0 >12 <12 9 lt ?13 <11 9 eq ret <5 <12 cl3.2 0 eq ?23 <11 1 + >11 <12 1 + >12 j5#wn";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const query = {};
    for (const [k, v] of url.searchParams) query[k] = v;
    const r = runPage(SOURCE, { method: "GET", path: url.pathname, query });
    return new Response(r.body, {
      status: r.status,
      headers: { "content-type": r.type },
    });
  },
};
