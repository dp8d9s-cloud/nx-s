// NX-S interpreter in JavaScript (Node / Workers-compatible core).
// Mirrors the Python reference semantics (nxstack.py + chax_pl_vm.py)
// for the v2.3 item set. TEXT values are wrapped in TextVal so the
// token/text type boundary (the injection wall) is preserved.
export class Trap extends Error {}
export class TextVal {
  constructor(s) { this.s = s; }
  toString() { return this.s; }
}
export class BuilderVal {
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

export function scan(text) {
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

export function parseSections(tokens) {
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

export function runProgram(text, { cap = null, pool = [], maxSteps = 200000 } = {}) {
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
    let curItem = -1;
    let curTok = null;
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
      curItem = pc - 1;
      curTok = tok;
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
        if (typeof a !== "number" || typeof b !== "number")
          throw new Trap(tok + " requires int operands");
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
            if (typeof val === "string") return new TextVal(val);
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
        if (typeof a !== "number" || typeof b !== "number")
          throw new Trap(tok + " requires int operands");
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
      else if (tok === "set" || (m = /^s"((?:\\.|[^"\\])*)"$/.exec(tok))) {
        // (v2.19: s"k" is the fused form; the key comes from the token)
        const v = pop(), k = m ? m[1].replace(/\\(.)/g, "$1") : pop(), mp = stack[stack.length - 1];
        if (!(mp instanceof Map)) throw new Trap("set: not a map");
        if (mp.size >= MAX_ITEMS) throw new Trap("map too large");
        mp.set(keyNorm(k), v);
      } else if (tok === "mget" || (m = /^g"((?:\\.|[^"\\])*)"$/.exec(tok))) {
        const k = m ? m[1].replace(/\\(.)/g, "$1") : pop(), mp = pop();
        if (!(mp instanceof Map) || !mp.has(keyNorm(k))) throw new Trap("mget: missing key");
        stack.push(mp.get(keyNorm(k)));
      } else if (tok === "has" || (m = /^h"((?:\\.|[^"\\])*)"$/.exec(tok))) {
        const k = m ? m[1].replace(/\\(.)/g, "$1") : pop(), mp = pop();
        if (!(mp instanceof Map)) throw new Trap("has: not a map");
        stack.push(mp.has(keyNorm(k)) ? 1 : 0);
      } else if (tok === "mlen") {
        const mp = pop();
        if (!(mp instanceof Map)) throw new Trap("mlen: not a map");
        stack.push(mp.size);
      } else if (tok === "mvals") {
        // v2.20: bulk values as a new list, insertion order.
        const mp = pop();
        if (!(mp instanceof Map)) throw new Trap("mvals: not a map");
        stack.push([...mp.values()]);
      } else if (tok === "mkeys") {
        // v2.20: bulk keys as a new list, insertion order. Text keys
        // are stored normalized (plain strings) and re-wrap to TEXT
        // so the list matches the VM's ChaXText elements.
        const mp = pop();
        if (!(mp instanceof Map)) throw new Trap("mkeys: not a map");
        stack.push([...mp.keys()].map((k) => typeof k === "string" ? new TextVal(k) : k));
      } else if (tok === "fold") {
        // v2.21: generic left fold. Stack [list, init, fid] -> the
        // result of fn(acc, elem) folded over a snapshot of the list;
        // the callee must take exactly 2 arguments. Calls go through
        // callFn, so the depth (64) and step limits bound the fold
        // exactly as they bound an explicit call loop.
        const fid = pop(), init = pop(), l = pop();
        if (!Array.isArray(l)) throw new Trap("fold: not a list");
        const fn = fns.get(fid);
        if (!fn) throw new Trap(`unknown function ${fid}`);
        if (fn.argc !== 2)
          throw new Trap("fold function must take exactly 2 arguments");
        let acc = init;
        for (const elem of [...l]) acc = callFn(fid, [acc, elem]);
        stack.push(acc);
      } else if (tok === "sum") {
        // v2.21: dedicated integer aggregate (int elements only,
        // mirroring the VM's LIST_SUM / LIST_SORT discipline).
        const l = pop();
        if (!Array.isArray(l)) throw new Trap("sum: not a list");
        let total = 0;
        for (const v of l) {
          if (typeof v !== "number" || !Number.isInteger(v))
            throw new Trap("sum requires an int list");
          total += v;
        }
        stack.push(total);
      } else if (tok === "mdel" || (m = /^d"((?:\\.|[^"\\])*)"$/.exec(tok))) {
        const k = m ? m[1].replace(/\\(.)/g, "$1") : pop(), mp = stack[stack.length - 1];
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
        } else {
          // Round 15 diagnostics: on the uncaught path, name the
          // faulting source item. The innermost frame annotates
          // first; the marker keeps outer frames from appending
          // their call site. Handlers still receive only code 1.
          if (e instanceof Trap && curTok !== null
              && !e.message.includes("[item ")) {
            throw new Trap(`${e.message} [item ${curItem}: ${curTok}]`);
          }
          throw e;
        }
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
export function runPage(source, request) {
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
