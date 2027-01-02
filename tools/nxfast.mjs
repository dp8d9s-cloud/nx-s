// NX-S fast runner: items are pre-decoded ONCE into numeric opcodes,
// then executed by a tight dispatch loop (V8 JITs it). Charter: the
// NUMERIC fast path (ints + floats, control flow, calls, switch,
// try) plus, since Round 15 (v2.19), stack-local TEXT: literals,
// cat / tlen / tchar / tslice / xeq with exactly nxs.mjs semantics.
// Round 23 extends the same stack-local charter to lists and maps
// (lst/psh/get/len/pop/rev/sort/lset, map/set/mget/has/mdel/mlen/
// mvals/mkeys plus the fused s"k"/g"k"/h"k"/d"k" forms, and fold /
// sum) with nxs.mjs-identical semantics. Charter boundaries for
// every structured value (TEXT, list, map): named registers and
// call arguments stay numeric (a structured store/argument traps
// instead of corrupting the Float64 register file); fold therefore
// runs only while its accumulator and elements stay numeric.
// JSON/regex/builder programs still belong on nxs.mjs; decode
// rejects them with a Trap instead of mis-running them.
import { scan, parseSections, Trap, TextVal } from "./nxs.mjs";

const OP = {
  PUSH: 1, LOADREG: 2, STORE: 3, ADD: 4, SUB: 5, MUL: 6, DIV: 7,
  EQ: 8, LT: 9, JMP: 10, JIF: 11, DUP: 12, RET: 13, CALL: 14, MOD: 15,
  NE: 16, LE: 17, NOT: 18, BAND: 19, BOR: 20, BXOR: 21, SHL: 22,
  SHR: 23, DRP: 24, SWP: 25, FADD: 26, FSUB: 27, FMUL: 28, FDIV: 29,
  FLT: 30, FEQ: 31, I2F: 32, F2I: 33, FSQRT: 34, TRY: 35, ENDTRY: 36,
  CALLV: 37, SWITCH: 38,
  // v2.19 TEXT (Round 15)
  PUSHT: 39, TCAT: 40, TLEN: 41, TCHAR: 42, TSLICE: 43, TXEQ: 44,
  // lists & maps (Round 23)
  LST: 45, PSH: 46, GET: 47, LLEN: 48, LPOP: 49, LREV: 50,
  LSORT: 51, LSET: 52, MAPN: 53, MSET: 54, MGET: 55, MHAS: 56,
  MDEL: 57, MLEN: 58, MVALS: 59, MKEYS: 60, FOLD: 61, SUM: 62,
  MSETK: 63, MGETK: 64, MHASK: 65, MDELK: 66,
};

const MAX_TEXT = 32768;
const MAX_ITEMS = 4096;
const asTextF = (v) => {
  if (!(v instanceof TextVal)) throw new Trap("expected TEXT");
  return v.s;
};
const keyNormF = (k) => (k instanceof TextVal ? k.s : k);

function decodeSwitch(tok, tables) {
  const inner = tok.slice(3, -1).trim();
  const parts = inner.length ? inner.split(/\s+/) : [];
  if (parts.length % 2 !== 0) throw new Trap("nxfast: bad switch");
  const cases = [];
  for (let k = 0; k < parts.length; k += 2) {
    const v = parts[k], target = Number(parts[k + 1]);
    if (v === "*") cases.push([2, 0, target]);
    else if (/^-?[0-9]+$/.test(v)) {
      const bi = BigInt(v);
      if (bi > 9223372036854775807n || bi < -9223372036854775808n)
        throw new Trap("integer literal out of i64 range");
      cases.push([0, Number(v), target]);
    }
    else throw new Trap("nxfast: text switch unsupported");
  }
  tables.push(cases);
  return [OP.SWITCH, tables.length - 1, 0];
}

function decode(items) {
  const tables = [];
  const texts = [];
  const code = items.map((tok) => {
    let m;
    if (tok.length >= 2 && tok.startsWith('"')) {
      texts.push(tok.slice(1, -1).replace(/\\(.)/g, "$1"));
      return [OP.PUSHT, texts.length - 1, 0];
    }
    if (/^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/.test(tok)) {
      if (!tok.includes(".")) {
        const bi = BigInt(tok);
        if (bi > 9223372036854775807n || bi < -9223372036854775808n)
          throw new Trap("integer literal out of i64 range");
      }
      return [OP.PUSH, Number(tok), 0];
    }
    if ((m = /^<([0-9]+)$/.exec(tok))) return [OP.LOADREG, Number(m[1]), 0];
    if ((m = /^>([0-9]+)$/.exec(tok))) return [OP.STORE, Number(m[1]), 0];
    if ((m = /^j([0-9]+)$/.exec(tok))) return [OP.JMP, Number(m[1]), 0];
    if ((m = /^\?([0-9]+)$/.exec(tok))) return [OP.JIF, Number(m[1]), 0];
    if ((m = /^cl([0-9]+)\.([0-9]+)$/.exec(tok)))
      return [OP.CALL, Number(m[1]), Number(m[2])];
    if ((m = /^clv([0-9]+)$/.exec(tok))) return [OP.CALLV, Number(m[1]), 0];
    if (tok.length >= 3 && tok[1] === '"' &&
        (tok[0] === "s" || tok[0] === "g" || tok[0] === "h" ||
         tok[0] === "d") &&
        (m = /^(.)"((?:\\.|[^"\\])*)"$/.exec(tok))) {
      // fused map forms s"k" / g"k" / h"k" / d"k" (v2.19). The
      // cheap prefix gate keeps ordinary tokens off the regex.
      texts.push(m[2].replace(/\\(.)/g, "$1"));
      const ti = texts.length - 1;
      if (m[1] === "s") return [OP.MSETK, ti, 0];
      if (m[1] === "g") return [OP.MGETK, ti, 0];
      if (m[1] === "h") return [OP.MHASK, ti, 0];
      return [OP.MDELK, ti, 0];
    }
    if ((m = /^f([0-9]+)$/.exec(tok))) return [OP.PUSH, Number(m[1]), 0];
    if ((m = /^try([0-9]+)$/.exec(tok))) return [OP.TRY, Number(m[1]), 0];
    if (tok.startsWith("sw{")) return decodeSwitch(tok, tables);
    switch (tok) {
      case "+": return [OP.ADD, 0, 0];
      case "-": return [OP.SUB, 0, 0];
      case "*": return [OP.MUL, 0, 0];
      case "/": return [OP.DIV, 0, 0];
      case "mod": return [OP.MOD, 0, 0];
      case "eq": return [OP.EQ, 0, 0];
      case "lt": return [OP.LT, 0, 0];
      case "ne": return [OP.NE, 0, 0];
      case "le": return [OP.LE, 0, 0];
      case "not": return [OP.NOT, 0, 0];
      case "band": return [OP.BAND, 0, 0];
      case "bor": return [OP.BOR, 0, 0];
      case "bxor": return [OP.BXOR, 0, 0];
      case "shl": return [OP.SHL, 0, 0];
      case "shr": return [OP.SHR, 0, 0];
      case "dup": return [OP.DUP, 0, 0];
      case "drp": return [OP.DRP, 0, 0];
      case "swp": return [OP.SWP, 0, 0];
      case "ret": return [OP.RET, 0, 0];
      case "endtry": return [OP.ENDTRY, 0, 0];
      case "f+": return [OP.FADD, 0, 0];
      case "f-": return [OP.FSUB, 0, 0];
      case "f*": return [OP.FMUL, 0, 0];
      case "f/": return [OP.FDIV, 0, 0];
      case "flt": return [OP.FLT, 0, 0];
      case "feq": return [OP.FEQ, 0, 0];
      case "i2f": return [OP.I2F, 0, 0];
      case "f2i": return [OP.F2I, 0, 0];
      case "fsqrt": return [OP.FSQRT, 0, 0];
      case "cat": return [OP.TCAT, 0, 0];
      case "tlen": return [OP.TLEN, 0, 0];
      case "tchar": return [OP.TCHAR, 0, 0];
      case "tslice": return [OP.TSLICE, 0, 0];
      case "xeq": return [OP.TXEQ, 0, 0];
      case "lst": return [OP.LST, 0, 0];
      case "psh": return [OP.PSH, 0, 0];
      case "get": return [OP.GET, 0, 0];
      case "len": return [OP.LLEN, 0, 0];
      case "pop": return [OP.LPOP, 0, 0];
      case "rev": return [OP.LREV, 0, 0];
      case "sort": return [OP.LSORT, 0, 0];
      case "lset": return [OP.LSET, 0, 0];
      case "map": return [OP.MAPN, 0, 0];
      case "set": return [OP.MSET, 0, 0];
      case "mget": return [OP.MGET, 0, 0];
      case "has": return [OP.MHAS, 0, 0];
      case "mdel": return [OP.MDEL, 0, 0];
      case "mlen": return [OP.MLEN, 0, 0];
      case "mvals": return [OP.MVALS, 0, 0];
      case "mkeys": return [OP.MKEYS, 0, 0];
      case "fold": return [OP.FOLD, 0, 0];
      case "sum": return [OP.SUM, 0, 0];
      default: throw new Trap(`nxfast: unsupported item ${tok}`);
    }
  });
  // Round 16 (generalized in Round 23): a function is plainFree when
  // it contains no TEXT op and no list/map op at all. When EVERY
  // function in the module is plainFree, no structured value can
  // exist anywhere (arguments and call returns included), and the
  // numeric-only loop below — the pre-Round-15 loop body — is exact.
  const plainFree = !code.some(([op]) =>
    op === OP.PUSHT || op === OP.TCAT || op === OP.TLEN ||
    op === OP.TCHAR || op === OP.TSLICE || op === OP.TXEQ ||
    op >= OP.LST);
  return { code, tables, texts, plainFree };
}

const bitOp = (tok, x, y) => {
  const a = BigInt(Math.trunc(x)), b = BigInt(Math.trunc(y));
  if (tok === OP.BAND) return Number(a & b);
  if (tok === OP.BOR) return Number(a | b);
  if (tok === OP.BXOR) return Number(a ^ b);
  if (b < 0n || b > 63n) throw new Trap("shift count out of range");
  if (tok === OP.SHL) return Number(BigInt.asIntN(64, a << b));
  return Number(a >> b);
};

export function runFast(text) {
  const sections = parseSections(scan(text));
  const fns = new Map(sections.map((s) => [s.fid, decode(s.items)]));
  const argcs = new Map(sections.map((s) => [s.fid, s.argc]));
  const modulePlainFree = [...fns.values()].every((f) => f.plainFree);

  let depth = 0;
  function callFn(fid, args) {
    if (++depth > 64) throw new Trap("call depth limit exceeded");
    try {
      return modulePlainFree ? callFnBodyNum(fid, args)
                             : callFnBody(fid, args);
    } finally {
      depth--;
    }
  }

  // Numeric-only loop (the pre-Round-15 body): no TEXT cases, no
  // STORE type guard, no argument type check. Reachable only when
  // the whole module is plainFree, so every value in flight is a
  // number by construction; the default case still traps fail-closed.
  function callFnBodyNum(fid, args) {
    const fn = fns.get(fid);
    if (!fn) throw new Trap(`unknown function ${fid}`);
    const { code, tables } = fn;
    const regs = new Float64Array(16);
    for (let i = 0; i < args.length; i++) regs[i] = args[i];
    const stack = [...args];
    const handlers = [];
    let pc = 0;
    let caught = true;
    while (caught) {
      caught = false;
      try {
        while (pc < code.length) {
          const [op, a, b] = code[pc++];
          switch (op) {
            case OP.PUSH: stack.push(a); break;
            case OP.LOADREG: stack.push(regs[a]); break;
            case OP.STORE: regs[a] = stack.pop(); break;
            case OP.ADD: { const y = stack.pop(); stack.push(stack.pop() + y); break; }
            case OP.SUB: { const y = stack.pop(); stack.push(stack.pop() - y); break; }
            case OP.MUL: { const y = stack.pop(); stack.push(stack.pop() * y); break; }
            case OP.DIV: {
              const y = stack.pop();
              if (y === 0) throw new Trap("division by zero");
              stack.push(Math.trunc(stack.pop() / y));
              break;
            }
            case OP.MOD: {
              const y = stack.pop(); const x = stack.pop();
              if (y === 0) throw new Trap("modulo by zero");
              stack.push(x - Math.trunc(x / y) * y);
              break;
            }
            case OP.EQ: { const y = stack.pop(); stack.push(stack.pop() === y ? 1 : 0); break; }
            case OP.LT: { const y = stack.pop(); stack.push(stack.pop() < y ? 1 : 0); break; }
            case OP.NE: { const y = stack.pop(); stack.push(stack.pop() !== y ? 1 : 0); break; }
            case OP.LE: { const y = stack.pop(); stack.push(stack.pop() <= y ? 1 : 0); break; }
            case OP.NOT: stack.push(stack.pop() === 0 ? 1 : 0); break;
            case OP.BAND: case OP.BOR: case OP.BXOR:
            case OP.SHL: case OP.SHR: {
              const y = stack.pop(); const x = stack.pop();
              stack.push(bitOp(op, x, y));
              break;
            }
            case OP.JMP: pc = a; break;
            case OP.JIF: if (stack.pop() !== 0) pc = a; break;
            case OP.DUP: stack.push(stack[stack.length - 1]); break;
            case OP.DRP: stack.pop(); break;
            case OP.SWP: {
              const y = stack.pop(); const x = stack.pop();
              stack.push(y, x);
              break;
            }
            case OP.CALL: {
              const callArgs = stack.splice(stack.length - b, b);
              stack.push(callFn(a, callArgs));
              break;
            }
            case OP.CALLV: {
              const fid2 = stack.pop();
              const callArgs = stack.splice(stack.length - a, a);
              stack.push(callFn(fid2, callArgs));
              break;
            }
            case OP.TRY: handlers.push({ target: a, depth: stack.length }); break;
            case OP.ENDTRY:
              if (!handlers.length) throw new Trap("endtry without try");
              handlers.pop();
              break;
            case OP.SWITCH: {
              const disc = stack.pop();
              for (const [kind, v, target] of tables[a]) {
                if (kind === 2 || disc === v) { pc = target; break; }
              }
              break;
            }
            case OP.FADD: { const y = stack.pop(); stack.push(stack.pop() + y); break; }
            case OP.FSUB: { const y = stack.pop(); stack.push(stack.pop() - y); break; }
            case OP.FMUL: { const y = stack.pop(); stack.push(stack.pop() * y); break; }
            case OP.FDIV: {
              const y = stack.pop();
              if (y === 0) throw new Trap("float division by zero");
              stack.push(stack.pop() / y);
              break;
            }
            case OP.FLT: { const y = stack.pop(); stack.push(stack.pop() < y ? 1 : 0); break; }
            case OP.FEQ: { const y = stack.pop(); stack.push(stack.pop() === y ? 1 : 0); break; }
            case OP.I2F: break;
            case OP.F2I: {
              const x = stack.pop();
              if (!Number.isFinite(x) || Math.abs(x) >= 9223372036854775808)
                throw new Trap("f2i out of range");
              stack.push(Math.trunc(x));
              break;
            }
            case OP.FSQRT: {
              const x = stack.pop();
              if (x < 0) throw new Trap("fsqrt of negative");
              stack.push(Math.sqrt(x));
              break;
            }
            case OP.RET: return stack.pop();
            default: throw new Trap(`nxfast: outside numeric fast path (op ${op})`);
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
    throw new Trap("fell off end");
  }

  function callFnBody(fid, args) {
    const fn = fns.get(fid);
    if (!fn) throw new Trap(`unknown function ${fid}`);
    const { code, tables, texts } = fn;
    for (const v of args) {
      if (typeof v !== "number")
        throw new Trap("nxfast: call arguments stay numeric (structured values are stack-local)");
    }
    const regs = new Float64Array(16);
    for (let i = 0; i < args.length; i++) regs[i] = args[i];
    const stack = [...args];
    const popText = () => asTextF(stack.pop());
    const handlers = [];
    let pc = 0;
    let caught = true;
    while (caught) {
      caught = false;
      try {
        while (pc < code.length) {
          const [op, a, b] = code[pc++];
          switch (op) {
            case OP.PUSH: stack.push(a); break;
            case OP.PUSHT: stack.push(new TextVal(texts[a])); break;
            case OP.LOADREG: stack.push(regs[a]); break;
            case OP.STORE: {
              const v = stack.pop();
              if (typeof v !== "number")
                throw new Trap("nxfast: registers stay numeric (structured values are stack-local)");
              regs[a] = v;
              break;
            }
            case OP.TCAT: {
              const b = popText(), a2 = popText();
              const out = a2 + b;
              if (out.length > MAX_TEXT) throw new Trap("text too large");
              stack.push(new TextVal(out));
              break;
            }
            case OP.TLEN: stack.push(Array.from(popText()).length); break;
            case OP.TCHAR: {
              const i = stack.pop(), s = popText();
              const chars = Array.from(s);
              if (i < 0 || i >= chars.length) throw new Trap("tchar out of range");
              stack.push(chars[i].codePointAt(0));
              break;
            }
            case OP.TSLICE: {
              const hi = stack.pop(), lo = stack.pop(), s = popText();
              const chars = Array.from(s);
              if (lo < 0 || hi < lo || hi > chars.length)
                throw new Trap("tslice out of range");
              stack.push(new TextVal(chars.slice(lo, hi).join("")));
              break;
            }
            case OP.TXEQ: {
              const b = popText(), a2 = popText();
              stack.push(a2 === b ? 1 : 0);
              break;
            }
            case OP.LST: stack.push([]); break;
            case OP.PSH: {
              const v = stack.pop(), l = stack[stack.length - 1];
              if (!Array.isArray(l)) throw new Trap("psh: not a list");
              if (l.length >= MAX_ITEMS) throw new Trap("list too large");
              l.push(v);
              break;
            }
            case OP.GET: {
              const idx = stack.pop(), l = stack.pop();
              if (!Array.isArray(l) || !Number.isInteger(idx) ||
                  idx < 0 || idx >= l.length)
                throw new Trap("get");
              stack.push(l[idx]);
              break;
            }
            case OP.LLEN: {
              const l = stack.pop();
              if (!Array.isArray(l)) throw new Trap("len: not a list");
              stack.push(l.length);
              break;
            }
            case OP.LPOP: {
              const l = stack.pop();
              if (!Array.isArray(l)) throw new Trap("pop requires a list");
              if (l.length === 0) throw new Trap("pop on empty list");
              stack.push(l.pop());
              break;
            }
            case OP.LREV: {
              const l = stack.pop();
              if (!Array.isArray(l)) throw new Trap("rev requires a list");
              stack.push([...l].reverse());
              break;
            }
            case OP.LSORT: {
              const l = stack.pop();
              if (!Array.isArray(l) ||
                  l.some((v) => typeof v !== "number"))
                throw new Trap("sort requires an int list");
              stack.push([...l].sort((x, y) => x - y));
              break;
            }
            case OP.LSET: {
              const v = stack.pop(), idx = stack.pop(),
                l = stack[stack.length - 1];
              if (!Array.isArray(l)) throw new Trap("lset requires a list");
              if (!Number.isInteger(idx) || idx < 0 || idx >= l.length)
                throw new Trap("list index out of range");
              l[idx] = v;
              break;
            }
            case OP.MAPN: stack.push(new Map()); break;
            case OP.MSET: case OP.MSETK: {
              const v = stack.pop();
              const k = op === OP.MSETK ? texts[a] : stack.pop();
              const mp = stack[stack.length - 1];
              if (!(mp instanceof Map)) throw new Trap("set: not a map");
              if (mp.size >= MAX_ITEMS) throw new Trap("map too large");
              mp.set(keyNormF(k), v);
              break;
            }
            case OP.MGET: case OP.MGETK: {
              const k = op === OP.MGETK ? texts[a] : stack.pop();
              const mp = stack.pop();
              if (!(mp instanceof Map) || !mp.has(keyNormF(k)))
                throw new Trap("mget: missing key");
              stack.push(mp.get(keyNormF(k)));
              break;
            }
            case OP.MHAS: case OP.MHASK: {
              const k = op === OP.MHASK ? texts[a] : stack.pop();
              const mp = stack.pop();
              if (!(mp instanceof Map)) throw new Trap("has: not a map");
              stack.push(mp.has(keyNormF(k)) ? 1 : 0);
              break;
            }
            case OP.MDEL: case OP.MDELK: {
              const k = op === OP.MDELK ? texts[a] : stack.pop();
              const mp = stack[stack.length - 1];
              if (!(mp instanceof Map)) throw new Trap("mdel: not a map");
              if (!mp.has(keyNormF(k))) throw new Trap("mdel: missing key");
              mp.delete(keyNormF(k));
              break;
            }
            case OP.MLEN: {
              const mp = stack.pop();
              if (!(mp instanceof Map)) throw new Trap("mlen: not a map");
              stack.push(mp.size);
              break;
            }
            case OP.MVALS: {
              const mp = stack.pop();
              if (!(mp instanceof Map)) throw new Trap("mvals: not a map");
              stack.push([...mp.values()]);
              break;
            }
            case OP.MKEYS: {
              const mp = stack.pop();
              if (!(mp instanceof Map)) throw new Trap("mkeys: not a map");
              stack.push([...mp.keys()].map(
                (k) => typeof k === "string" ? new TextVal(k) : k));
              break;
            }
            case OP.FOLD: {
              const fid2 = stack.pop(), init = stack.pop(),
                l = stack.pop();
              if (!Array.isArray(l)) throw new Trap("fold: not a list");
              if (!fns.has(fid2)) throw new Trap(`unknown function ${fid2}`);
              if (argcs.get(fid2) !== 2)
                throw new Trap("fold function must take exactly 2 arguments");
              let acc = init;
              for (const elem of [...l]) {
                if (typeof acc !== "number" ||
                    typeof elem !== "number")
                  throw new Trap("nxfast: fold values stay numeric (structured values are stack-local)");
                acc = callFn(fid2, [acc, elem]);
              }
              stack.push(acc);
              break;
            }
            case OP.SUM: {
              const l = stack.pop();
              if (!Array.isArray(l)) throw new Trap("sum: not a list");
              let total = 0;
              for (const v of l) {
                if (typeof v !== "number" || !Number.isInteger(v))
                  throw new Trap("sum requires an int list");
                total += v;
              }
              stack.push(total);
              break;
            }
            case OP.ADD: { const y = stack.pop(); stack.push(stack.pop() + y); break; }
            case OP.SUB: { const y = stack.pop(); stack.push(stack.pop() - y); break; }
            case OP.MUL: { const y = stack.pop(); stack.push(stack.pop() * y); break; }
            case OP.DIV: {
              const y = stack.pop();
              if (y === 0) throw new Trap("division by zero");
              stack.push(Math.trunc(stack.pop() / y));
              break;
            }
            case OP.MOD: {
              const y = stack.pop(); const x = stack.pop();
              if (y === 0) throw new Trap("modulo by zero");
              stack.push(x - Math.trunc(x / y) * y);
              break;
            }
            case OP.EQ: { const y = stack.pop(); const x = stack.pop();
              if (typeof x !== "number" || typeof y !== "number")
                throw new Trap("eq requires int operands");
              stack.push(x === y ? 1 : 0); break; }
            case OP.LT: { const y = stack.pop(); const x = stack.pop();
              if (typeof x !== "number" || typeof y !== "number")
                throw new Trap("lt requires int operands");
              stack.push(x < y ? 1 : 0); break; }
            case OP.NE: { const y = stack.pop(); const x = stack.pop();
              if (typeof x !== "number" || typeof y !== "number")
                throw new Trap("ne requires int operands");
              stack.push(x !== y ? 1 : 0); break; }
            case OP.LE: { const y = stack.pop(); const x = stack.pop();
              if (typeof x !== "number" || typeof y !== "number")
                throw new Trap("le requires int operands");
              stack.push(x <= y ? 1 : 0); break; }
            case OP.NOT: stack.push(stack.pop() === 0 ? 1 : 0); break;
            case OP.BAND: case OP.BOR: case OP.BXOR:
            case OP.SHL: case OP.SHR: {
              const y = stack.pop(); const x = stack.pop();
              stack.push(bitOp(op, x, y));
              break;
            }
            case OP.JMP: pc = a; break;
            case OP.JIF: if (stack.pop() !== 0) pc = a; break;
            case OP.DUP: stack.push(stack[stack.length - 1]); break;
            case OP.DRP: stack.pop(); break;
            case OP.SWP: {
              const y = stack.pop(); const x = stack.pop();
              stack.push(y, x);
              break;
            }
            case OP.CALL: {
              const callArgs = stack.splice(stack.length - b, b);
              stack.push(callFn(a, callArgs));
              break;
            }
            case OP.CALLV: {
              const fid2 = stack.pop();
              const callArgs = stack.splice(stack.length - a, a);
              stack.push(callFn(fid2, callArgs));
              break;
            }
            case OP.TRY: handlers.push({ target: a, depth: stack.length }); break;
            case OP.ENDTRY:
              if (!handlers.length) throw new Trap("endtry without try");
              handlers.pop();
              break;
            case OP.SWITCH: {
              const disc = stack.pop();
              for (const [kind, v, target] of tables[a]) {
                if (kind === 2 || disc === v) { pc = target; break; }
              }
              break;
            }
            case OP.FADD: { const y = stack.pop(); stack.push(stack.pop() + y); break; }
            case OP.FSUB: { const y = stack.pop(); stack.push(stack.pop() - y); break; }
            case OP.FMUL: { const y = stack.pop(); stack.push(stack.pop() * y); break; }
            case OP.FDIV: {
              const y = stack.pop();
              if (y === 0) throw new Trap("float division by zero");
              stack.push(stack.pop() / y);
              break;
            }
            case OP.FLT: { const y = stack.pop(); stack.push(stack.pop() < y ? 1 : 0); break; }
            case OP.FEQ: { const y = stack.pop(); stack.push(stack.pop() === y ? 1 : 0); break; }
            case OP.I2F: break;
            case OP.F2I: {
              const x = stack.pop();
              if (!Number.isFinite(x) || Math.abs(x) >= 9223372036854775808)
                throw new Trap("f2i out of range");
              stack.push(Math.trunc(x));
              break;
            }
            case OP.FSQRT: {
              const x = stack.pop();
              if (x < 0) throw new Trap("fsqrt of negative");
              stack.push(Math.sqrt(x));
              break;
            }
            case OP.RET: return stack.pop();
            default: throw new Trap(`bad op ${op}`);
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
    throw new Trap("fell off end");
  }

  try {
    return callFn(0, []);
  } catch (e) {
    if (e instanceof RangeError) throw new Trap("resource limit");
    throw e;
  }
}
