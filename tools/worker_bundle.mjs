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
const keyNorm = (k) => isText(k) ? k.s : k;
const isText = (v) => v instanceof TextVal;
const asText = (v) => {
  if (!isText(v)) throw new Trap("expected TEXT");
  return v.s;
};
const escHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;")
  .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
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
        const mp = pop();
        if (!(mp instanceof Map)) throw new Trap("mvals: not a map");
        stack.push([...mp.values()]);
      } else if (tok === "mkeys") {
        const mp = pop();
        if (!(mp instanceof Map)) throw new Trap("mkeys: not a map");
        stack.push([...mp.keys()].map((k) => typeof k === "string" ? new TextVal(k) : k));
      } else if (tok === "fold") {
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
const SOURCE = "s1 7 1 cap0 val >0 <0 \"path\" mget >1 <1 \"/\" xeq ?68 <1 \"/game\" xeq ?701 <1 \"/guess\" xeq ?905 <1 \"/omikuji\" xeq ?141 <1 \"/harrier\" xeq ?684 <1 \"/fact\" xeq ?198 <1 \"/fib\" xeq ?298 <1 \"/prime\" xeq ?397 <1 \"/sort\" xeq ?527 <1 \"/bench\" xeq ?628 <1 \"/about\" xeq ?659 404 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>404 — ページがありません</h2><p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 <0 \"query\" mget >1 <1 \"name\" has ?81 \"ゲスト\" >2 j85 <1 \"name\" mget >2 <2 esc >2 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<div class='hero'><div class='logo'>NX-S</div>\" psh \"<p class='tag'>AIが書くためだけに設計された、実行できる言語。</p></div>\" psh \"<div class='card'><p>ようこそ、\" psh <2 psh \" さん。</p><p class='sub'>このサイトはNX-Sのプログラムがサーバー側で組み立てています。HTMLも、計算も、ルーティングも全部NX-Sです。</p></div>\" psh \"<p><a href='https://github.com/dp8d9s-cloud/nx-s'><b>GitHub リポジトリ</b></a> — ソースコード・仕様書・テストを公開しています。</p>\" psh \"<div class='grid'>\" psh \"<div class='card'><div class='num'>606</div><p>生成トークン（16課題）</p><p class='sub'>Bloodは1,152 — 約半分で同じ課題を全正解</p></div>\" psh \"<div class='card'><div class='num'>5.4 ns</div><p>1命令あたり（C変換）</p><p class='sub'>ネイティブのBlood（6.0 ns）を逆転 — インタプリタの壁を越えた</p></div>\" psh \"<div class='card'><div class='num'>16 KB</div><p>配布バイナリ</p><p class='sub'>Bloodは127 KB — 約7.8倍軽い</p></div>\" psh \"<div class='card'><div class='num'>9勝0敗</div><p>対Blood全面対決（互角2）</p><p class='sub'>テキスト生成でも 3.17 vs 3.47 µs/rep で逆転（保全ハーネス実測） — 全軸で負けなし</p></div>\" psh \"</div>\" psh \"<h2>遊んでみる</h2><div class='grid'>\" psh \"<div class='card'><p><b>階乗</b></p><form action='/fact' method='get'><input name='n' type='number' min='0' max='20' value='5'> <button>計算</button></form></div>\" psh \"<div class='card'><p><b>フィボナッチ</b></p><form action='/fib' method='get'><input name='n' type='number' min='1' max='90' value='10'> <button>計算</button></form></div>\" psh \"<div class='card'><p><b>素数判定</b></p><form action='/prime' method='get'><input name='n' type='number' min='2' max='1000000' value='97'> <button>判定</button></form></div>\" psh \"<div class='card'><p><b>NX HARRIER</b></p><p>疑似3Dシューティング。ゲームロジック全部を NX-S で書き、ブラウザで毎フレーム実行しています。</p><p><a href='/harrier'>出撃する</a></p></div>\" psh \"<div class='card'><p><b>NX BUSTER</b></p><p>ロックマンX風2Dアクション。ダッシュ、壁キック、チャージショットまで、ゲームロジック全部を NX-S で書いています。</p><p><a href='https://nxs-runtime.dp8d9s.workers.dev/buster'>出撃する</a></p></div>\" psh \"<div class='card'><p><b>三目並べ</b></p><p>CPU と対戦。盤面は3進数の数字ひとつで URL に載っています。</p><p><a href='/game'>対戦する</a></p></div>\" psh \"<div class='card'><p><b>数当てゲーム</b></p><p>部屋番号ごとに決まる 1〜100 の数を当てるゲーム。</p><p><a href='/guess'>遊ぶ</a></p></div>\" psh \"</div>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 7 2 cap0 val 5 mod >5 <5 0 eq ?169 <5 1 eq ?172 <5 2 eq ?175 <5 3 eq ?178 \"凶\" >6 j181 \"大吉\" >6 j181 \"吉\" >6 j181 \"中吉\" >6 j181 \"小吉\" >6 j181 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>おみくじ</h2><div class='card'><div class='num'>\" psh <6 psh \"</div><p>NX-S の乱数 capability（HOST_RANDOM）で引いています。開くたびに結果が変わります。</p><p><a href='/omikuji'>もう一度引く</a> ／ <a href='/'>Homeへ戻る</a></p></div>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 <0 \"query\" mget >1 <1 \"n\" has ?211 5 >5 j216 <1 \"n\" mget num >5 <5 20 swp lt ?283 <5 cl1.1 >6 lst >7 <5 0 eq ?233 <5 >8 j235 1 >8 <8 0 eq ?248 <7 <8 psh >7 <8 1 - >8 j235 <7 \" × \" join >7 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>階乗</h2><div class='card'><p class='num'>\" psh <7 psh \" = \" psh <6 str txt psh \"</p><p class='sub'>\" psh <5 str txt psh \"! を再帰関数で計算しました。</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>階乗</h2><div class='card'><p>n は 20 までです（21! は64bit整数に収まりません）。</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 <0 \"query\" mget >1 <1 \"n\" has ?311 10 >5 j316 <1 \"n\" mget num >5 <5 90 swp lt ?382 <5 0 eq ?382 lst >7 0 >8 1 >9 0 >10 <10 <5 lt ?338 j353 <7 <8 psh >7 <8 <9 + <9 >8 >9 <10 1 + >10 j333 <7 \", \" join >7 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>フィボナッチ数列</h2><div class='card'><p>F(0) から F(\" psh <5 str txt psh \"-1) まで：</p><p class='num' style='font-size:19px'>\" psh <7 psh \"</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>フィボナッチ</h2><div class='card'><p>n は 1 から 90 の間でお願いします。</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 <0 \"query\" mget >1 <1 \"n\" has ?410 97 >5 j415 <1 \"n\" mget num >5 <5 2 lt ?512 1000000 <5 lt ?512 2 >8 0 >9 <8 <8 * <5 swp lt ?452 <5 dup <8 / <8 * - 0 eq ?449 <8 1 + >8 j427 <8 >9 j452 <9 0 eq ?491 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>素数判定</h2><div class='card'><p class='num'>\" psh <5 str txt psh \" = \" psh <9 str txt psh \" × \" psh <5 <9 / str txt psh \"</p><p>素数ではありません。</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>素数判定</h2><div class='card'><p class='num'>\" psh <5 str txt psh \"</p><p>素数です。</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>素数判定</h2><div class='card'><p>n は 2 以上 1,000,000 以下でお願いします。</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 <0 \"query\" mget >1 <1 \"q\" has ?540 \"5 2 9 1 7\" >5 j544 <1 \"q\" mget >5 <5 esc >2 <5 \" \" split >6 lst >7 0 >8 <8 <6 len lt ?561 j573 <7 <6 <8 get num psh >7 <8 1 + >8 j555 <7 sort >7 lst >9 0 >8 <8 <7 len lt ?586 j599 <9 <7 <8 get str txt psh >9 <8 1 + >8 j580 <9 \" \" join >6 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>ソート</h2><div class='card'><p>入力： \" psh <2 psh \"</p><p class='num' style='font-size:19px'>\" psh <6 psh \"</p><p class='sub'>スペース区切りの整数を split → num → sort → join で並べ替えました。</p></div>\" psh \"<div class='card'><form action='/sort' method='get'><input name='q' value='5 2 9 1 7' style='width:260px'> <button>並べ替える</button></form></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>ベンチマーク — Blood との直接対決</h2>\" psh \"<div class='card'><p><b>AI生成（同一モデル・同一8課題×2）</b></p><p>成功率：全形式 16/16</p><p>生成トークン：NX-S <span class='num'>606</span> / Python 622 / Blood 1,152</p></div>\" psh \"<div class='card'><p><b>実行速度（剰余ループ・ns/命令）</b></p><p>NX-S（C変換）<span class='num'>5.4</span> / Blood（ネイティブ）6.03 / NX-S（JS）296 / NX-S（Python VM）10,731</p></div>\" psh \"<div class='card'><p><b>テキスト生成（30,000文字の構築・µs/rep）</b></p><p>NX-S（C変換）<span class='num'>3.17</span> / Blood 3.47 µs/rep — 保全ハーネス（bench_text）で再測定し、ビルダーのセグメントキャッシュで逆転</p></div>\" psh \"<div class='card'><p><b>float（sqrt 20万回の合計・ms）</b></p><p>NX-S 0.85〜0.90 / Blood 0.83 — 互角（保全ハーネス実測・誤差帯域で入れ替わる）</p></div>\" psh \"<div class='card'><p><b>全面対決スコア</b></p><p>勝ち9（生成トークン／整数／テキスト／サイズ／ビルド／正規表現／例外／権限境界）・互角2（float／JSON）・負け0</p></div>\" psh \"<div class='card'><p><b>配布とビルド</b></p><p>バイナリ：NX-S 16 KB / Blood 127 KB</p><p>ビルド時間：NX-S 0.08秒 / Blood 2.6秒</p></div>\" psh \"<div class='card'><p><b>トークン効率（同一プログラム）</b></p><p>NX-S は Python 比 −18%、旧NX比 −43%（cl100k／Qwen両トークナイザで同順位）</p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>About NX-S</h2>\" psh \"<div class='card'><p>NX-S は、ちゃ（dots）が2026年9月に作った AI/Executor 向け言語 CHA-X/PL を土台に、人間の可読性を捨てて AI の生成に全振りした新しい生成面です。</p></div>\" psh \"<div class='card'><p><b>設計の柱</b></p><p>・書き方は1通りだけ（canonical）— 迷う余地を文法から消す</p><p>・スタック式でトークンを最小化 — レジスタ番地を書かない</p><p>・チェックサム付き — 壊れた生成は実行前に落ちる</p><p>・権限は capability 境界で fail-closed — 許可された操作しか呼べない</p><p>・TEXT型で文字列を隔離 — 入力はエスケープなしにHTMLへ混ざらない</p></div>\" psh \"<div class='card'><p><b>実行の道は3つ</b></p><p>参照VM（Python）／ JSランタイム（このサイト）／ C変換（ネイティブ）。同じプログラムが全部で動きます。C変換は型付きコード生成・エスケープ解析・ロープ構造ビルダーで、テキスト生成でもネイティブ言語を上回ります。</p></div>\" psh \"<div class='card'><p><b>ソースコード（GitHub）</b></p><p>仕様書・実装・テスト一式を公開しています：<a href='https://github.com/dp8d9s-cloud/nx-s'>github.com/dp8d9s-cloud/nx-s</a></p></div>\" psh \"<p><a href='/'>Homeへ戻る</a></p>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<div class='hero'><div class='logo' style='font-size:44px'>NX HARRIER</div><p class='tag'>疑似3Dシューティング。ゲームロジックの全て（敵・弾・ボス・アイテム・ステージ進行）を NX-S プログラムが毎フレーム計算し、JSは描画と入力と音だけを担います。</p></div><style>#cvwrap:fullscreen{display:flex;align-items:center;justify-content:center}#cvwrap:fullscreen canvas{width:100%;height:auto;max-height:100%}</style><div id='cvwrap' style='background:rgb(11,6,32);border:1px solid rgb(30,41,59);border-radius:12px;overflow:hidden'><canvas id='cv' width='960' height='540' style='width:100%;display:block;touch-action:none'></canvas></div><div style='display:flex;gap:8px;margin:10px 0;flex-wrap:wrap'><button id='bgmb' type='button'>BGM ON</button><button id='fpsb' type='button'>60FPS</button><button id='fsb' type='button'>FULLSCREEN</button></div><p class='sub'>操作： 矢印キーで移動 / Space か Z でショット / Enter でスタート。スマホ・タブレットはドラッグで移動＋自動ショット、タップでスタート。20キルごとにステージが進み、3ステージごとにボス戦。アイテムを取ると15秒ツインショット。</p>\" psh \"<script type='module'>import { runProgram } from 'https://nxs-runtime.dp8d9s.workers.dev/runtime.mjs';let SRC = '';try { SRC = (await (await fetch('https://nxs-runtime.dp8d9s.workers.dev/harrier.nxs')).text()).trim(); } catch (e) { }const cv = document.getElementById('cv');const ctx = cv.getContext('2d');const PAL = ['#0b0620','#ffffff','#241243','#1a0533','#3d0a54','#12082e','#22d3ee','#ff2e88','#5b1049','#ff8c1a','#19f0ff','#7a4a21','#22c55e','#9ca3af','#facc15','#ef4444'];const ASSETS = { 1: 'https://nxs-runtime.dp8d9s.workers.dev/assets/boss.svg' };const IMGS = {};for (const id in ASSETS) { const im = new Image(); im.crossOrigin = 'anonymous'; im.onload = () => { IMGS[id] = im; }; im.src = ASSETS[id]; }function drawImg(id, x, y, w, h) { const im = IMGS[id]; if (im) { ctx.drawImage(im, x, y, w, h); return; } const cx = x + w / 2, cy = y + h / 2; ctx.fillStyle = PAL[15]; ctx.beginPath(); ctx.arc(cx, cy, w / 2, 0, 6.2832); ctx.fill(); ctx.fillStyle = PAL[7]; ctx.beginPath(); ctx.arc(cx, cy, w / 3, 0, 6.2832); ctx.fill(); ctx.fillStyle = PAL[9]; ctx.beginPath(); ctx.arc(cx, cy, w / 6, 0, 6.2832); ctx.fill(); }const state = new Array(320).fill(0);state[10] = (Date.now() % 2147483646) + 1;state[15] = parseInt(localStorage.getItem('nxharrier_best') || '0', 10) || 0;let keys = 0, touchBits = 0, frame = 0, best = state[15];const KEYMAP = { ArrowLeft: 1, ArrowRight: 2, ArrowUp: 4, ArrowDown: 8, Space: 16, KeyZ: 16, Enter: 32 };addEventListener('keydown', e => { ensureAudio(); const b = KEYMAP[e.code]; if (b) { keys |= b; e.preventDefault(); } });addEventListener('keyup', e => { const b = KEYMAP[e.code]; if (b) keys &= ~b; });function playerScreen() { const p = 218; return [480 + state[0] * p / 10000, 205 + 330 * p / 300 - state[1] * p / 10000]; }function touchPos(t) { const r = cv.getBoundingClientRect(); return [(t.clientX - r.left) * 960 / r.width, (t.clientY - r.top) * 540 / r.height]; }cv.addEventListener('touchstart', e => { e.preventDefault(); ensureAudio(); touchBits = 48; }, { passive: false });cv.addEventListener('touchmove', e => { e.preventDefault(); const pos = touchPos(e.changedTouches[0]); const ps = playerScreen(); let b = 16; if (pos[0] < ps[0] - 24) b |= 1; if (pos[0] > ps[0] + 24) b |= 2; if (pos[1] < ps[1] - 24) b |= 4; if (pos[1] > ps[1] + 24) b |= 8; touchBits = b; }, { passive: false });cv.addEventListener('touchend', e => { e.preventDefault(); touchBits = 0; }, { passive: false });const cap = (ns, act) => { if (ns === 7 && act === 20) return { __result: true, value: [state, keys | touchBits, frame], code: 0, confidence: 255, delta: {} }; throw new Error('cap'); };let AC = null, bgmOn = true, bgmTimer = null, bStep = 0;const BASS = [55, 0, 55, 55, 82.4, 0, 55, 55, 65.4, 0, 65.4, 65.4, 98, 0, 73.4, 0];const ARP = [220, 261.6, 329.6, 440, 523.3, 440, 329.6, 261.6];function tone(f, t, type, g) { if (!AC || !f) return; const o = AC.createOscillator(); const gn = AC.createGain(); o.type = type; o.frequency.value = f; gn.gain.setValueAtTime(g, AC.currentTime); gn.gain.exponentialRampToValueAtTime(0.001, AC.currentTime + t); o.connect(gn); gn.connect(AC.destination); o.start(); o.stop(AC.currentTime + t); }function ensureAudio() { if (AC) { if (AC.state === 'suspended') AC.resume(); return; } try { AC = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { } if (AC && !bgmTimer) bgmTimer = setInterval(bgmTick, 214); }function bgmTick() { if (!bgmOn || !AC) return; const s = bStep++; tone(BASS[s % 16], 0.2, 'sawtooth', 0.045); tone(ARP[s % 8], 0.11, 'square', 0.018); if (s % 32 === 0) tone(110, 0.5, 'triangle', 0.05); }function sfx(code) { if (!code) return; ensureAudio(); if (!AC) return; if (code === 1) tone(880, 0.08, 'square', 0.05); else if (code === 2) tone(160, 0.25, 'sawtooth', 0.12); else if (code === 3) tone(90, 0.4, 'sawtooth', 0.15); else if (code === 4) { tone(220, 0.7, 'triangle', 0.15); setTimeout(() => tone(110, 0.9, 'triangle', 0.15), 150); } else if (code === 5) { tone(660, 0.12, 'square', 0.08); setTimeout(() => tone(990, 0.18, 'square', 0.08), 90); } else if (code === 6) { tone(523.3, 0.14, 'square', 0.07); setTimeout(() => tone(659.3, 0.14, 'square', 0.07), 110); setTimeout(() => tone(784, 0.3, 'square', 0.07), 220); } }function render(d) { ctx.save(); if (state[16] > 0) ctx.translate((Math.random() * 10 - 5) | 0, (Math.random() * 10 - 5) | 0); let i = 0; while (i < d.length) { const op = d[i++]; if (op === 1) { ctx.fillStyle = PAL[d[i + 4]]; ctx.fillRect(d[i], d[i + 1], d[i + 2], d[i + 3]); i += 5; } else if (op === 2) { ctx.fillStyle = PAL[d[i + 3]]; ctx.beginPath(); ctx.arc(d[i], d[i + 1], d[i + 2], 0, 6.2832); ctx.fill(); i += 4; } else if (op === 3) { ctx.strokeStyle = PAL[d[i + 4]]; ctx.lineWidth = d[i + 5]; ctx.beginPath(); ctx.moveTo(d[i], d[i + 1]); ctx.lineTo(d[i + 2], d[i + 3]); ctx.stroke(); i += 6; } else if (op === 4) { ctx.fillStyle = PAL[d[i + 4]]; ctx.font = 'bold ' + d[i + 3] + 'px monospace'; ctx.fillText(String.fromCharCode(d[i]), d[i + 1], d[i + 2] + d[i + 3]); i += 5; } else if (op === 5) { drawImg(d[i], d[i + 1], d[i + 2], d[i + 3], d[i + 4]); i += 5; } else break; } ctx.restore(); }const bgmb = document.getElementById('bgmb');bgmb.onclick = () => { bgmOn = !bgmOn; bgmb.textContent = bgmOn ? 'BGM ON' : 'BGM OFF'; ensureAudio(); };let fps60 = true;const fpsb = document.getElementById('fpsb');fpsb.onclick = () => { fps60 = !fps60; fpsb.textContent = fps60 ? '60FPS' : '30FPS'; };document.getElementById('fsb').onclick = () => { const el = document.getElementById('cvwrap'); if (document.fullscreenElement) document.exitFullscreen(); else if (el.requestFullscreen) el.requestFullscreen(); };if ('serviceWorker' in navigator) { try { navigator.serviceWorker.register('/sw.js'); } catch (e) { } }let lastDraw = [], last = 0, acc = 0, flip = false;function logicStep() { frame++; if (!SRC) { lastDraw = []; return; } let draw = []; try { draw = runProgram(SRC, { cap, maxSteps: 200000 }); } catch (e) { draw = []; } lastDraw = draw; sfx(state[12]); if (state[15] > best) { best = state[15]; try { localStorage.setItem('nxharrier_best', String(best)); } catch (e) { } } }function loop(ts) { requestAnimationFrame(loop); if (!last) last = ts; let dt = ts - last; last = ts; if (dt > 250) dt = 250; acc += dt; let stepped = false; while (acc >= 16.7) { acc -= 16.7; logicStep(); stepped = true; } if (stepped) { flip = !flip; if (fps60 || flip) render(lastDraw); } }requestAnimationFrame(loop);</script>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 <0 \"query\" mget >2 <2 \"s\" has ?712 0 >5 j717 <2 \"s\" mget num >5 <2 \"m\" has ?722 j795 <2 \"m\" mget num >6 <6 8 swp lt ?795 <5 cl5.1 0 eq ?738 j795 <5 <6 cl3.2 0 eq ?745 j795 <5 <6 1 cl4.3 >5 <5 cl5.1 1 eq ?775 <5 cl7.1 ?785 <5 cl6.1 >6 <5 <6 2 cl4.3 >5 <5 cl5.1 2 eq ?780 <5 cl7.1 ?785 j790 \"あなたの勝ち！\" >9 0 >8 j810 \"CPUの勝ち\" >9 0 >8 j810 \"引き分け\" >9 0 >8 j810 \"あなたの番です\" >9 1 >8 j810 <5 cl5.1 >7 <7 1 eq ?775 <7 2 eq ?780 <5 cl7.1 ?785 j790 200 >4 lst >12 0 >10 <10 9 lt ?821 j880 <5 <10 cl3.2 >11 <11 1 eq ?840 <11 2 eq ?845 <8 ?850 <12 \"<div class='cell'>·</div>\" psh >12 j875 <12 \"<div class='cell x'>X</div>\" psh >12 j875 <12 \"<div class='cell o'>O</div>\" psh >12 j875 <12 \"<a class='cell' href='/game?s=\" <5 str txt cat \"&m=\" cat <10 str txt cat \"'>\" cat <10 1 + str txt cat \"</a>\" cat psh >12 j875 <10 1 + >10 j816 <12 \"\" join >13 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>三目並べ</h2><div class='card'><p>\" psh <9 psh \"</p><div class='board'>\" psh <13 psh \"</div><p class='sub'>空きマスの数字を選ぶと、そこに X を置いて CPU が応手します。盤面の状態は URL の中の数字ひとつ（3進数）で表されています。</p><p><a href='/game'>最初から</a> ／ <a href='/'>Homeへ戻る</a></p></div>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 <0 \"query\" mget >2 <2 \"room\" has ?928 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>数当てゲーム</h2><div class='card'><p>部屋番号を決めてください。その部屋では AI が 1〜100 の数を1つ思い浮かべています。答えは部屋番号から決まるので、途中で変わることはありません。</p><form action='/guess'><input name='room' inputmode='numeric' placeholder='部屋番号'><button>入室</button></form></div>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 <2 \"room\" mget num >5 <5 cl8.1 >6 <2 \"g\" has ?947 200 >4 0 >8 \"数を思い浮かべました。1〜100 の予想をどうぞ\" >9 j1009 <2 \"g\" mget num >7 <2 \"t\" has ?959 0 >8 j964 <2 \"t\" mget num >8 <8 1 + >8 <7 <6 eq ?986 <7 <6 lt ?981 \"もっと小さい数です\" >9 200 >4 j1009 \"もっと大きい数です\" >9 200 >4 j1009 200 >4 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>数当てゲーム</h2><div class='card'><p>正解！ 答えは \" psh <6 psh \" でした。</p><p>\" psh <8 psh \" 回で当てました。</p><p><a href='/guess'>別の部屋で遊ぶ</a> ／ <a href='/'>Homeへ戻る</a></p></div>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 lst \"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NX-S — AIが書くための言語</title><meta property='og:title' content='NX-S — AI専用言語'><meta property='og:description' content='AI専用言語NX-S。サイトもゲームも全部NX-S。'><meta property='og:type' content='website'><meta name='twitter:card' content='summary'><meta name='theme-color' content='#0b0620'><link rel='manifest' href='/manifest.webmanifest'><link rel='icon' href='/icon.svg'><style>*{margin:0;box-sizing:border-box}body{background:rgb(9,11,17);color:rgb(226,232,240);font-family:ui-monospace,Menlo,Consolas,monospace;line-height:1.7}a{color:rgb(103,232,249);text-decoration:none}a:hover{text-decoration:underline}.wrap{max-width:880px;margin:0 auto;padding:28px 20px 64px}nav{display:flex;gap:16px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid rgb(30,41,59);margin-bottom:8px}nav b{color:rgb(226,232,240)}.hero{padding:52px 0 20px}.logo{font-size:68px;font-weight:800;letter-spacing:-2px;background:linear-gradient(90deg,rgb(103,232,249),rgb(167,139,250));-webkit-background-clip:text;background-clip:text;color:transparent}.tag{font-size:19px;color:rgb(148,163,184)}.card{background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:14px;padding:22px;margin:16px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}.num{font-size:29px;font-weight:700;color:rgb(103,232,249)}.sub{color:rgb(148,163,184);font-size:14px}input{background:rgb(2,6,23);border:1px solid rgb(51,65,85);color:rgb(226,232,240);border-radius:8px;padding:8px 12px;font:inherit;width:110px}button{background:rgb(8,145,178);color:rgb(255,255,255);border:0;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}code{background:rgb(30,41,59);border-radius:6px;padding:2px 7px}footer{margin-top:52px;color:rgb(100,116,139);font-size:13px;border-top:1px solid rgb(30,41,59);padding-top:18px}h2{margin:24px 0 8px}p{margin:8px 0}.board{display:grid;grid-template-columns:repeat(3,92px);gap:8px;margin:18px 0}.cell{display:flex;align-items:center;justify-content:center;height:92px;font-size:32px;background:rgb(15,23,42);border:1px solid rgb(30,41,59);border-radius:12px;color:rgb(226,232,240)}a.cell:hover{border-color:rgb(103,232,249);text-decoration:none}.cell.x{color:rgb(103,232,249)}.cell.o{color:rgb(167,139,250)}</style></head><body><div class='wrap'>\" psh \"<nav><b>NX-S</b><a href='/'>Home</a><a href='/harrier'>ハリアー</a><a href='/game'>三目並べ</a><a href='/guess'>数当て</a><a href='/omikuji'>おみくじ</a><a href='/fact'>階乗</a><a href='/fib'>フィボナッチ</a><a href='/prime'>素数判定</a><a href='/sort'>ソート</a><a href='/bench'>ベンチ</a><a href='/about'>About</a></nav>\" psh \"<h2>数当てゲーム</h2><div class='card'><p>部屋 \" psh <5 psh \" — \" psh <9 psh \"</p><p>予想回数: \" psh <8 psh \"</p><form action='/guess'><input type='hidden' name='room' value='\" psh <5 psh \"'><input type='hidden' name='t' value='\" psh <8 psh \"'><input name='g' inputmode='numeric' placeholder='1〜100'><button>予想する</button></form><p><a href='/guess'>部屋を変える</a> ／ <a href='/'>Homeへ戻る</a></p></div>\" psh \"<footer>このページはNX-Sプログラムが生成しています。Powered by NX-S / CHA-X。</footer></div></body></html>\" psh \"\" join >3 j1042 map \"status\" <4 set \"body\" <3 set ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret fn2.1 >5 1 <5 0 eq ?13 3 * <5 1 - >5 j2 ret fn3.2 >6 >5 <6 0 eq ?15 <5 3 / >5 <6 1 - >6 j2 <5 3 mod ret fn4.3 >9 >6 >5 <5 <6 cl3.2 <9 swp - <6 cl2.1 * <5 + ret fn5.1 >5 lst 0 psh 1 psh 2 psh 3 psh 4 psh 5 psh 6 psh 7 psh 8 psh 0 psh 3 psh 6 psh 1 psh 4 psh 7 psh 2 psh 5 psh 8 psh 0 psh 4 psh 8 psh 2 psh 4 psh 6 psh >10 0 >11 <11 8 lt ?59 0 ret <11 3 * >12 <10 <12 get >13 <10 <12 1 + get >14 <10 <12 2 + get >15 <5 <13 cl3.2 >6 <6 0 eq ?107 <5 <14 cl3.2 >7 <6 <7 eq ?96 j107 <5 <15 cl3.2 >7 <6 <7 eq ?105 j107 <6 ret <11 1 + >11 j53 fn6.1 >5 0 >11 <11 9 lt ?8 j31 <5 <11 cl3.2 0 eq ?15 j26 <5 <11 2 cl4.3 >12 <12 cl5.1 2 eq ?89 j26 <11 1 + >11 j3 0 >11 <11 9 lt ?38 j61 <5 <11 cl3.2 0 eq ?45 j56 <5 <11 1 cl4.3 >12 <12 cl5.1 1 eq ?89 j56 <11 1 + >11 j33 <5 4 cl3.2 0 eq ?68 j70 4 ret 0 >11 <11 9 lt ?78 99 ret <5 <11 cl3.2 0 eq ?89 <11 1 + >11 j72 <11 ret fn8.1 911 * 3571 + 1000003 mod 100 mod 1 + ret fn7.1 >5 0 >11 0 >12 <12 9 lt ?13 <11 9 eq ret <5 <12 cl3.2 0 eq ?23 <11 1 + >11 <12 1 + >12 j5#kp";
const MANIFEST = "{\"name\": \"NX Harrier\", \"short_name\": \"Harrier\", \"start_url\": \"/harrier\", \"scope\": \"/\", \"display\": \"fullscreen\", \"orientation\": \"any\", \"background_color\": \"#0b0620\", \"theme_color\": \"#0b0620\", \"icons\": [{\"src\": \"/icon.svg\", \"sizes\": \"any\", \"type\": \"image/svg+xml\", \"purpose\": \"any\"}]}";
const SW_BODY = "const C = 'nxh-v2';self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(C).then(c => c.addAll(['/harrier', '/manifest.webmanifest', '/icon.svg']))); });self.addEventListener('activate', e => { e.waitUntil(self.clients.claim()); });self.addEventListener('fetch', e => { e.respondWith(fetch(e.request).then(r => { const cp = r.clone(); caches.open(C).then(c => c.put(e.request, cp)); return r; }).catch(() => caches.match(e.request))); });";
const ICON_SVG = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 512 512'><rect width='512' height='512' rx='90' fill='#0b0620'/><path d='M256 80 L402 402 L256 326 L110 402 Z' fill='#19f0ff'/><circle cx='256' cy='246' r='36' fill='#ff2e88'/></svg>";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/manifest.webmanifest") {
      return new Response(MANIFEST, {
        headers: { "content-type": "application/manifest+json; charset=utf-8",
                   "cache-control": "public, max-age=3600" },
      });
    }
    if (url.pathname === "/sw.js") {
      return new Response(SW_BODY, {
        headers: { "content-type": "text/javascript; charset=utf-8",
                   "cache-control": "no-cache" },
      });
    }
    if (url.pathname === "/icon.svg") {
      return new Response(ICON_SVG, {
        headers: { "content-type": "image/svg+xml",
                   "cache-control": "public, max-age=86400" },
      });
    }
    const query = {};
    for (const [k, v] of url.searchParams) query[k] = v;
    let r;
    try {
      r = runPage(SOURCE, { method: "GET", path: url.pathname, query });
    } catch (e) {
      // Round 22: a program trap (usually bad input, e.g. /sort
      // with a non-number) is a 400 with a short reason; anything
      // else is a host internal error and stays a generic 500.
      if (e instanceof Trap) {
        let reason = String(e.message || "program trap");
        const cut = reason.indexOf(" [item ");
        if (cut >= 0) reason = reason.slice(0, cut);
        reason = reason
          .replace(/[\r\n]+/g, " ").slice(0, 80);
        return new Response("bad request: " + reason, {
          status: 400,
          headers: { "content-type": "text/plain; charset=utf-8" },
        });
      }
      return new Response("internal error", { status: 500 });
    }
    return new Response(r.body, {
      status: r.status,
      headers: { "content-type": r.type },
    });
  },
};
