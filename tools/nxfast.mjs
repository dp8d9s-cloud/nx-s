// NX-S fast runner: items are pre-decoded ONCE into numeric opcodes,
// then executed by a tight dispatch loop (V8 JITs it). Charter: the
// NUMERIC fast path (ints + floats, control flow, calls, switch,
// try) plus, since Round 15 (v2.19), stack-local TEXT: literals,
// cat / tlen / tchar / tslice / xeq with exactly nxs.mjs semantics.
// Charter boundaries for TEXT: named registers and call arguments
// stay numeric (a TEXT store/argument traps instead of corrupting
// the Float64 register file), and list/map/JSON/regex programs
// still belong on nxs.mjs; decode rejects them with a Trap instead
// of mis-running them.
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
};

const MAX_TEXT = 32768;
const asTextF = (v) => {
  if (!(v instanceof TextVal)) throw new Trap("expected TEXT");
  return v.s;
};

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
      default: throw new Trap(`nxfast: unsupported item ${tok}`);
    }
  });
  // Round 16: a function is textFree when it contains no TEXT op at
  // all. When EVERY function in the module is textFree, no TEXT value
  // can exist anywhere (arguments and call returns included), and the
  // numeric-only loop below — the pre-Round-15 loop body — is exact.
  const textFree = !code.some(([op]) =>
    op === OP.PUSHT || op === OP.TCAT || op === OP.TLEN ||
    op === OP.TCHAR || op === OP.TSLICE || op === OP.TXEQ);
  return { code, tables, texts, textFree };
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
  const moduleTextFree = [...fns.values()].every((f) => f.textFree);

  let depth = 0;
  function callFn(fid, args) {
    if (++depth > 64) throw new Trap("call depth limit exceeded");
    try {
      return moduleTextFree ? callFnBodyNum(fid, args)
                            : callFnBody(fid, args);
    } finally {
      depth--;
    }
  }

  // Numeric-only loop (the pre-Round-15 body): no TEXT cases, no
  // STORE type guard, no argument type check. Reachable only when
  // the whole module is textFree, so every value in flight is a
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
        throw new Trap("nxfast: call arguments stay numeric (TEXT is stack-local)");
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
                throw new Trap("nxfast: registers stay numeric (TEXT is stack-local)");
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
