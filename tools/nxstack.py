"""CHA-X/NX-S — stack-surface syntax for NX (v1 direction).

Motivation (BENCH_20261231.md): under cl100k, register operand lists like
",0,1" cost ~4 tokens each, while a whitespace-separated stack spelling of
the same program cost 8 tokens vs NX v0's 34. NX-S removes register
bookkeeping from the surface: values flow on a compile-time simulated
stack allocated onto CHA-X registers, then compile through the unchanged
ProgramIR -> CXB1 path. Named registers (>n / <n) remain for loop
variables. Stack depth at every item is static; jump targets must be
entered with exactly the linear-flow depth of that item.
CAP ns/act must be compile-time constants (from literal pushes), and cap
arguments must occupy consecutive stack slots — both enforced with
structured errors.
"""
from __future__ import annotations

import re
import struct

from chax_pl_compiler import IRInstruction, ProgramIR
from nx import NxError, checksum, with_checksum

STACK_BASE = 16  # registers 0..15 are named; stack slots start here

_BINOPS = {"+": "I64_ADD", "-": "I64_SUB", "*": "I64_MUL", "/": "I64_DIV",
           "eq": "I64_EQ", "lt": "I64_LT", "teq": "TOKEN_EQ",
           "mod": "I64_MOD",
           # v2.8
           "ne": "I64_NE", "le": "I64_LE", "band": "I64_AND",
           "bor": "I64_OR", "bxor": "I64_XOR", "shl": "I64_SHL",
           "shr": "I64_SHR", "find": "TEXT_FIND",
           # v2.9 float arithmetic
           "f+": "F64_ADD", "f-": "F64_SUB", "f*": "F64_MUL",
           "f/": "F64_DIV", "flt": "F64_LT", "feq": "F64_EQ",
           # v2.14 regex search
           "rxf": "TEXT_REGEX_FIND"}

_UNARY = {"i2f": "I64_TO_F64", "f2i": "F64_TO_I64", "fsqrt": "F64_SQRT",
          "fstr": "F64_TO_TEXT", "jparse": "JSON_PARSE",
          "jstr": "JSON_STRINGIFY", "tsort": "TEXT_SORT",
          "bfin": "TEXT_BUILDER_FINISH"}


def _unescape(raw: str) -> str:
    return re.sub(r"\\(.)", lambda m: m.group(1), raw)


def _parse_switch(tok: str, at: int):
    """sw{ <value> <target> ... [* <target>] } -> case list.

    Values are text literals or ints; targets are item indices (the
    nxasm form @label is resolved before this parser sees the token).
    """
    inner = tok[3:-1]
    parts: list[str] = []
    i = 0
    while i < len(inner):
        if inner[i] == " ":
            i += 1
            continue
        if inner[i] == '"':
            j = i + 1
            while j < len(inner):
                if inner[j] == "\\":
                    j += 2
                    continue
                if inner[j] == '"':
                    break
                j += 1
            parts.append(inner[i:j + 1])
            i = j + 1
            continue
        j = i
        while j < len(inner) and inner[j] != " ":
            j += 1
        parts.append(inner[i:j])
        i = j
    if len(parts) % 2 != 0:
        raise NxError(at, tok, "value/target pairs in switch", tok, ())
    cases = []
    for k in range(0, len(parts), 2):
        value_tok, target_tok = parts[k], parts[k + 1]
        if not re.fullmatch(r"[0-9]+", target_tok):
            raise NxError(at, tok, "numeric switch target", target_tok, ())
        target = int(target_tok)
        if value_tok == "*":
            cases.append(("default", None, target))
        elif value_tok.startswith('"'):
            cases.append(("text", _unescape(value_tok[1:-1]), target))
        elif re.fullmatch(r"-?[0-9]+", value_tok):
            cases.append(("int", int(value_tok), target))
        else:
            raise NxError(at, tok, "text or int switch case", value_tok, ())
    return cases
_DELTA = {"push": 1, "load": 1, "loadtext": 1, "loadreg": 1, "dup": 1, "binop": -1,
          "t2u": 0, "ver": 0, "rc": 0, "cf": 0, "dg": -1, "drp": -1,
          "swp": 0, "store": -1, "chk": 0, "ret": -1, "jmp": 0, "jif": -1,
          "trp": 0,
          # v2.1 data extension
          "lst": 1, "map": 1, "psh": -1, "get": -1, "len": 0,
          "lset": -2,
          "set": -2, "mget": -1, "has": -1,
          # v2.2 token extension
          "cat": -1, "join": -1, "str": 0, "esc": 0, "val": 0, "xeq": -1,
          "txt": 0,
          # v2.4 web-input extension
          "num": 0,
          # v2.6 text inspection
          "tlen": 0, "tchar": -1, "tslice": -2,
          # v2.7 bulk transforms
          "sort": 0, "split": -1,
          # v2.8 unary / list / map extras
          "not": 0, "pop": 0, "rev": 0, "mlen": 0, "mdel": -1,
          # v2.9 / v2.10
          "pushf": 1, "i2f": 0, "f2i": 0, "fsqrt": 0, "fstr": 0,
          "jparse": 0, "jstr": 0,
          # v2.16 text builder
          "bnew": 1, "badd": -1, "bfin": 0,
          # v2.11+
          "tsort": 0, "pushfid": 1, "try": 0, "endtry": 0,
          "switch": -1,
          # v2.19 map shorthand sugar (Round 15): fused literal-key
          # map ops; deltas are net (map slot is reused in place).
          "mgetlit": 0, "msetlit": -1, "mhaslit": 0, "mdellit": 0,
          # v2.20 bulk map access (Round 16): map -> new list.
          "mvals": 0, "mkeys": 0,
          # v2.21 aggregation (Round 17): fold pops list+init+fid and
          # pushes the result; sum is a unary aggregate like len.
          "fold": -2, "sum": 0}


def _items(text: str) -> list:
    if "#" not in text:
        raise NxError(-1, text, "'#<chk>' suffix", "missing", (with_checksum(text),))
    body, chk = text.rsplit("#", 1)
    # Canonical body has no trailing space before '#'. Accept a checksum
    # computed over either the raw body or the stripped body: generators
    # split on this convention in bench round 3 (16/16 one way or the
    # other), so the parser, not the writer, absorbs the ambiguity.
    if chk != checksum(body) and chk != checksum(body.strip()):
        want = checksum(body.strip())
        raise NxError(-1, text, f"checksum {want}", chk,
                      (body.strip() + "#" + want,))
    # Scanner (not a plain split) so string literals may contain spaces.
    text_body = body.strip()
    tokens: list[str] = []
    i = 0
    while i < len(text_body):
        if text_body[i] == " ":
            i += 1
            continue
        if text_body.startswith("sw{", i):
            j = i + 3
            in_lit = False
            while j < len(text_body):
                ch = text_body[j]
                if in_lit:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == '"':
                        in_lit = False
                elif ch == '"':
                    in_lit = True
                elif ch == "}":
                    break
                j += 1
            if j >= len(text_body):
                raise NxError(-1, text_body[i:], "closing }", "unterminated switch", ())
            tokens.append(text_body[i:j + 1])
            i = j + 1
            continue
        if text_body[i] == '"':
            j = i + 1
            while j < len(text_body):
                if text_body[j] == "\\":
                    j += 2
                    continue
                if text_body[j] == '"':
                    break
                j += 1
            if j >= len(text_body):
                raise NxError(-1, text_body[i:], "closing quote", "unterminated literal", ())
            tokens.append(text_body[i:j + 1])
            i = j + 1
            continue
        j = i
        while j < len(text_body) and text_body[j] != " ":
            j += 1
        tokens.append(text_body[i:j])
        i = j
    if not tokens or tokens[0] != "s1":
        raise NxError(-1, tokens[0] if tokens else "", "header 's1'", body[:24], ())
    return tokens[1:]


def _parse_item(tok: str, at: int):
    if len(tok) >= 2 and tok.startswith('"') and tok.endswith('"'):
        return ("loadlit", _unescape(tok[1:-1]))
    if re.fullmatch(r"-?(0|[1-9][0-9]*)\.[0-9]+", tok):
        return ("pushf", float(tok))
    if re.fullmatch(r"(0|[1-9][0-9]*)", tok):
        value = int(tok)
        if value > (1 << 63) - 1:
            raise NxError(at, tok, "integer literal out of i64 range",
                          "", ())
        return ("push", value)
    if re.fullmatch(r"-[1-9][0-9]*", tok):
        value = int(tok)
        if value < -(1 << 63):
            raise NxError(at, tok, "integer literal out of i64 range",
                          "", ())
        return ("push", value)
    if tok.startswith("^") and tok[1:].isdigit():
        return ("load", int(tok[1:]))
    if tok in _BINOPS:
        return ("binop", _BINOPS[tok])
    if tok in ("t2u", "dup", "drp", "swp", "ver", "rc", "cf", "dg", "chk", "ret",
               "lst", "psh", "get", "len", "lset", "map", "set", "mget", "has",
               "cat", "join", "str", "esc", "val", "xeq", "txt", "num",
               "tlen", "tchar", "tslice", "sort", "split",
               "bnew", "badd", "bfin",
               "not", "pop", "rev", "mlen", "mdel", "mvals", "mkeys",
               "fold", "sum",
               "i2f", "f2i", "fsqrt", "fstr", "jparse", "jstr",
               "tsort", "endtry"):
        return (tok, None)
    m = re.fullmatch(r">([0-9]+)", tok)
    if m:
        return ("store", int(m.group(1)))
    m = re.fullmatch(r"<([0-9]+)", tok)
    if m:
        return ("loadreg", int(m.group(1)))
    m = re.fullmatch(r"j([0-9]+)", tok)
    if m:
        return ("jmp", int(m.group(1)))
    m = re.fullmatch(r"\?([0-9]+)", tok)
    if m:
        return ("jif", int(m.group(1)))
    m = re.fullmatch(r"fn([0-9]+)\.([0-9]+)", tok)
    if m:
        return ("fndef", (int(m.group(1)), int(m.group(2))))
    m = re.fullmatch(r"cl([0-9]+)\.([0-9]+)", tok)
    if m:
        return ("call", (int(m.group(1)), int(m.group(2))))
    m = re.fullmatch(r"clv([0-9]+)", tok)
    if m:
        return ("callv", int(m.group(1)))
    m = re.fullmatch(r"cap([0-9]+)", tok)
    if m:
        return ("cap", int(m.group(1)))
    m = re.fullmatch(r"try([0-9]+)", tok)
    if m:
        return ("try", int(m.group(1)))
    m = re.fullmatch(r"f([0-9]+)", tok)
    if m:
        return ("pushfid", int(m.group(1)))
    m = re.fullmatch(r'([gshd])"((?:\\.|[^"\\])*)"', tok)
    if m:
        # v2.19 shorthand: g"k" / s"k" / h"k" / d"k" fuse the literal
        # key push with mget / set / has / mdel. Keys are single
        # whitespace-free tokens by construction (the scanner splits
        # on spaces); keys with spaces use the long form.
        kind = {"g": "mgetlit", "s": "msetlit",
                "h": "mhaslit", "d": "mdellit"}[m.group(1)]
        return (kind, _unescape(m.group(2)))
    if tok.startswith("sw{") and tok.endswith("}"):
        return ("switch", _parse_switch(tok, at))
    m = re.fullmatch(r"trp([0-9]+)", tok)
    if m:
        return ("trp", int(m.group(1)))
    raise NxError(at, tok, "known NX-S item", tok, ("7", "+", "eq", "cap0", "ret"))


def _fold_binop(opname, av, bv, af, bf):
    """Compile-time fold of a literal binop, or None to emit the op.

    Mirrors reference-VM semantics exactly; operations that would
    trap at runtime (div/mod by zero, bad shift counts, float div by
    zero) are never folded, so the trap still happens at runtime.
    """
    def trunc_div(x, y):
        q = abs(x) // abs(y)
        return q if (x < 0) == (y < 0) else -q

    def wrap(x):
        # NX-S integer semantics are i64 two's-complement wrap
        # (v2.17): a folded constant must equal what the C AOT
        # computes at runtime, so fold results wrap into i64.
        return ((x + (1 << 63)) % (1 << 64)) - (1 << 63)

    if av is not None and bv is not None:
        a, b = av, bv
        if opname == "I64_ADD":
            return ("int", wrap(a + b))
        if opname == "I64_SUB":
            return ("int", wrap(a - b))
        if opname == "I64_MUL":
            return ("int", wrap(a * b))
        if opname == "I64_DIV":
            return None if b == 0 else ("int", wrap(trunc_div(a, b)))
        if opname == "I64_MOD":
            return None if b == 0 else ("int", a - trunc_div(a, b) * b)
        if opname == "I64_EQ":
            return ("int", int(a == b))
        if opname == "I64_LT":
            return ("int", int(a < b))
        if opname == "I64_NE":
            return ("int", int(a != b))
        if opname == "I64_LE":
            return ("int", int(a <= b))
        if opname == "I64_AND":
            return ("int", a & b)
        if opname == "I64_OR":
            return ("int", a | b)
        if opname == "I64_XOR":
            return ("int", a ^ b)
        if opname == "I64_SHL":
            if b < 0 or b > 63:
                return None
            v = (a << b) & 0xFFFFFFFFFFFFFFFF
            return ("int", v - (1 << 64) if v >= (1 << 63) else v)
        if opname == "I64_SHR":
            if b < 0 or b > 63:
                return None
            return ("int", a >> b)
        return None
    if af is not None and bf is not None:
        a, b = af, bf
        if opname == "F64_ADD":
            return ("float", a + b)
        if opname == "F64_SUB":
            return ("float", a - b)
        if opname == "F64_MUL":
            return ("float", a * b)
        if opname == "F64_DIV":
            return None if b == 0.0 else ("float", a / b)
        if opname == "F64_LT":
            return ("int", int(a < b))
        if opname == "F64_EQ":
            return ("int", int(a == b))
    return None


def _item_delta(kind, arg) -> int:
    if kind == "cap":
        return -(arg + 2) + 1
    if kind == "call":
        return -arg[1] + 1
    if kind == "callv":
        return -arg - 1 + 1
    return _DELTA[kind]


def _tokenize_items(text: str):
    """Raw source -> (items, pool) with literals resolved to loadtext."""
    raw_items = [_parse_item(t, i) for i, t in enumerate(_items(text))]
    pool: list = []
    items = []
    for kind, arg in raw_items:
        if kind == "loadlit":
            if arg not in pool:
                pool.append(arg)
            items.append(("loadtext", pool.index(arg)))
        elif kind in ("mgetlit", "msetlit", "mhaslit", "mdellit"):
            if arg not in pool:
                pool.append(arg)
            items.append((kind, pool.index(arg)))
        elif kind == "switch":
            cases = []
            for vkind, vval, target in arg:
                if vkind == "text":
                    if vval not in pool:
                        pool.append(vval)
                    cases.append(("text", pool.index(vval), target))
                else:
                    cases.append((vkind, vval, target))
            items.append(("switch", cases))
        else:
            items.append((kind, arg))
    return items, pool


def _compile_item_list(items, preloaded: int = 0):
    """Compile one function's items. `preloaded` is the argument count:
    registers 0..preloaded-1 start on the stack (CHA-X CALL convention).

    Stack slots are POSITIONAL: the value at stack position i always
    lives in the same register, whichever control-flow path produced it.
    That makes register identity at jump merges correct by construction
    (an earlier sequential allocator silently returned wrong values when
    two paths reached one item with the value in different registers).
    """
    depths: list = []
    d = preloaded
    handler_base: dict[int, int] = {}
    for idx, (kind, arg) in enumerate(items):
        if idx in handler_base:
            # A trap-handler block starts a fresh depth domain: the
            # handler is entered with the trap code on the stack, i.e.
            # at (depth of its try item) + 1, regardless of fall-through.
            d = handler_base[idx]
        depths.append(d)
        if kind == "try":
            if arg in handler_base and handler_base[arg] != d + 1:
                raise NxError(idx, kind,
                              "one handler depth per target item",
                              f"{handler_base[arg]} vs {d + 1}", ())
            handler_base[arg] = d + 1
        d += _item_delta(kind, arg)
        if d < 0:
            raise NxError(idx, kind, "non-negative stack depth", str(d), ())
    # jump-site depth consistency: after the jump item's own pop (jif),
    # depth must equal the target item's linear depth.
    run = preloaded
    for idx, (kind, arg) in enumerate(items):
        if idx in handler_base:
            run = handler_base[idx]
        run += _item_delta(kind, arg)
        if kind in ("jmp", "jif"):
            if arg >= len(items):
                raise NxError(idx, kind, f"target item < {len(items)}", str(arg), ())
            if depths[arg] != run:
                raise NxError(idx, kind,
                              f"stack depth {depths[arg]} at target item {arg}",
                              f"depth {run} at jump", ())
        elif kind == "try":
            if arg >= len(items):
                raise NxError(idx, kind, f"target item < {len(items)}", str(arg), ())
            if depths[arg] != depths[idx] + 1:
                raise NxError(idx, kind,
                              f"stack depth {depths[idx] + 1} at handler item {arg}",
                              f"depth {depths[arg]} at handler", ())
        elif kind == "switch":
            for _vk, _vv, target in arg:
                if target >= len(items):
                    raise NxError(idx, kind, f"target item < {len(items)}", str(target), ())
                if depths[target] != run:
                    raise NxError(idx, kind,
                                  f"stack depth {depths[target]} at case item {target}",
                                  f"depth {run} at switch", ())

    def slot_reg(pos: int) -> int:
        return pos if pos < preloaded else STACK_BASE + pos - preloaded

    total_slots = max([dd - preloaded for dd in depths] + [d - preloaded, 0])
    next_temp = [STACK_BASE + total_slots]

    def temp_block(n: int) -> int:
        base = next_temp[0]
        next_temp[0] += n
        return base

    instrs: list = []
    stack: list = list(range(preloaded))  # slot registers, top at end
    const_of: dict = {}    # reg -> literal value when known
    fconst_of: dict = {}   # reg -> float literal when known
    const_item: dict = {}  # reg -> item index that produced the constant
    clean: dict = {}       # slot reg -> named reg it was loaded from and
                           # still holds (identity; in-place container
                           # mutations do not break it)
    prev_mark = [0]

    def _kill(reg: int) -> None:
        clean.pop(reg, None)
        if reg < STACK_BASE:
            for k in [k for k, v in clean.items() if v == reg]:
                clean.pop(k, None)

    _MUTATE_FIRST = {"LIST_PUSH", "LIST_SET", "TEXT_BUILDER_ADD", "MAP_SET", "MAP_DEL"}
    _NO_WRITE = {"JMP", "JMP_IF", "RET", "TRAP", "NOP", "CHECKPOINT",
                 "TRY", "TRY_END"}

    def _scan_writes() -> None:
        for ins in instrs[prev_mark[0]:]:
            nm, ops = ins.name, ins.operands
            if nm in _MUTATE_FIRST or nm in _NO_WRITE:
                continue
            if ops:
                _kill(ops[0])
        prev_mark[0] = len(instrs)
    item_instr_index: list = []
    fixups: list = []
    jump_targets: set = set()
    for _kind, _arg in items:
        if _kind in ("jmp", "jif", "try"):
            jump_targets.add(_arg)
        elif _kind == "switch":
            for _vk, _vv, _t in _arg:
                jump_targets.add(_t)

    def wrote(reg: int, value=None) -> None:
        if value is None:
            const_of.pop(reg, None)
        else:
            const_of[reg] = value
        fconst_of.pop(reg, None)
        const_item.pop(reg, None)

    def wfrote(reg: int, value, item_idx: int) -> None:
        const_of.pop(reg, None)
        fconst_of[reg] = value
        const_item[reg] = item_idx

    def push_reg() -> int:
        return slot_reg(len(stack))

    for idx, (kind, arg) in enumerate(items):
        item_instr_index.append(len(instrs))
        if idx in jump_targets:
            clean.clear()
        _scan_writes()
        if idx in handler_base:
            # Trap entry: rebuild the positional stack for the handler
            # domain (top slot holds the trap code); constants unknown.
            stack = [slot_reg(p) for p in range(depths[idx])]
            const_of.clear()
            fconst_of.clear()
            const_item.clear()
            clean.clear()
        if len(stack) != depths[idx]:
            raise NxError(idx, kind, f"stack depth {depths[idx]}",
                          f"simulated {len(stack)}", ())
        if kind == "push":
            r = push_reg()
            if arg >= 0:
                instrs.append(IRInstruction("U64_CONST", (r, arg)))
            else:
                # U64_CONST is unsigned; synthesize negatives as 0 - N.
                t = temp_block(2)
                instrs.append(IRInstruction("U64_CONST", (t, 0)))
                instrs.append(IRInstruction("U64_CONST", (t + 1, -arg)))
                instrs.append(IRInstruction("I64_SUB", (r, t, t + 1)))
            wrote(r, arg)
            if arg >= 0:
                const_item[r] = idx
            stack.append(r)
        elif kind == "pushf":
            r = push_reg()
            bits = struct.unpack("<Q", struct.pack("<d", arg))[0]
            instrs.append(IRInstruction("F64_CONST", (r, bits)))
            wfrote(r, arg, idx)
            stack.append(r)
        elif kind in _UNARY:
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction(_UNARY[kind], (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "load":
            r = push_reg()
            instrs.append(IRInstruction("LOAD_CONST", (r, arg)))
            wrote(r)
            stack.append(r)
        elif kind == "loadtext":
            r = push_reg()
            instrs.append(IRInstruction("LOAD_TEXT", (r, arg)))
            wrote(r)
            stack.append(r)
        elif kind == "loadreg":
            if arg >= STACK_BASE:
                raise NxError(idx, f"<{arg}", "named register < 16", str(arg), ())
            r = push_reg()
            instrs.append(IRInstruction("MOV", (r, arg)))
            wrote(r)
            stack.append(r)
            clean[r] = arg
        elif kind == "store":
            if arg >= STACK_BASE:
                raise NxError(idx, f">{arg}", "named register < 16", str(arg), ())
            if clean.get(stack[-1]) == arg:
                stack.pop()  # elided: the register already holds this
                             # very object (only in-place mutations of
                             # it may have happened since the load)
            else:
                instrs.append(IRInstruction("MOV", (arg, stack.pop())))
        elif kind == "dup":
            r = push_reg()
            instrs.append(IRInstruction("MOV", (r, stack[-1])))
            if stack[-1] in const_of:
                wrote(r, const_of[stack[-1]])
            else:
                wrote(r)
            if stack[-1] in clean:
                clean[r] = clean[stack[-1]]
            stack.append(r)
        elif kind == "drp":
            stack.pop()
        elif kind == "swp":
            a, b = stack[-2], stack[-1]
            if a != b:
                scratch = temp_block(1)
                instrs.append(IRInstruction("MOV", (scratch, a)))
                instrs.append(IRInstruction("MOV", (a, b)))
                instrs.append(IRInstruction("MOV", (b, scratch)))
                ca, cb = const_of.get(a), const_of.get(b)
                wrote(a, cb)
                wrote(b, ca)
            # NOTE: the register contents were swapped by the MOVs, so
            # the stack list (positions) stays as-is.
        elif kind == "binop":
            b = stack.pop()
            a = stack.pop()
            r = push_reg()
            folded = _fold_binop(arg, const_of.get(a), const_of.get(b),
                                 fconst_of.get(a), fconst_of.get(b))
            if (folded is not None and a != b
                    and const_item.get(a) not in (None,)
                    and const_item.get(a) not in jump_targets
                    and const_item.get(b) not in jump_targets
                    and len(instrs) >= 2
                    and instrs[-1].name in ("U64_CONST", "F64_CONST")
                    and instrs[-1].operands[0] == b
                    and instrs[-2].name in ("U64_CONST", "F64_CONST")
                    and instrs[-2].operands[0] == a):
                # Adjacent literal fold: drop the two const loads and
                # emit the computed constant. Only when neither push
                # item is a jump target (indices would shift).
                instrs.pop()
                instrs.pop()
                fkind, value = folded
                if fkind == "int":
                    if value >= 0:
                        instrs.append(IRInstruction("U64_CONST", (r, value)))
                    else:
                        t = temp_block(2)
                        instrs.append(IRInstruction("U64_CONST", (t, 0)))
                        instrs.append(IRInstruction("U64_CONST", (t + 1, -value)))
                        instrs.append(IRInstruction("I64_SUB", (r, t, t + 1)))
                    wrote(r, value)
                    if value >= 0:
                        const_item[r] = idx
                else:
                    bits = struct.unpack("<Q", struct.pack("<d", value))[0]
                    instrs.append(IRInstruction("F64_CONST", (r, bits)))
                    wfrote(r, value, idx)
            else:
                instrs.append(IRInstruction(arg, (r, a, b)))
                wrote(r)
            stack.append(r)
        elif kind == "t2u":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TOKEN_TO_U64", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "ver":
            instrs.append(IRInstruction("VERIFY", (stack[-1],)))
        elif kind in ("rc", "cf"):
            a = stack.pop()
            r = push_reg()
            name = "RESULT_CODE" if kind == "rc" else "RESULT_CONFIDENCE"
            instrs.append(IRInstruction(name, (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "dg":
            key_reg = stack.pop()
            res = stack.pop()
            if key_reg not in const_of:
                raise NxError(idx, "dg",
                              "delta key as a literal const id (push)",
                              "computed value", ())
            r = push_reg()
            instrs.append(IRInstruction(
                "RESULT_DELTA_GET", (r, res, const_of[key_reg])))
            wrote(r)
            stack.append(r)
        elif kind == "chk":
            instrs.append(IRInstruction("CHECKPOINT", (0,)))
        elif kind in ("cap", "call"):
            if kind == "cap":
                fid, argc = None, arg
            else:
                fid, argc = arg
            args = [stack.pop() for _ in range(argc)][::-1]
            if kind == "cap":
                act_r = stack.pop()
                ns_r = stack.pop()
                if ns_r not in const_of or act_r not in const_of:
                    raise NxError(idx, f"cap{argc}",
                                  "constant ns and act (literal pushes)",
                                  "computed value", ("1 22 cap0",))
            if args and args == list(range(args[0], args[0] + argc)):
                arg_base = args[0]
            elif args:
                arg_base = temp_block(argc)
                for i, src in enumerate(args):
                    instrs.append(IRInstruction("MOV", (arg_base + i, src)))
            r = push_reg()
            if kind == "cap":
                instrs.append(IRInstruction(
                    "CAP_CALL", (r, const_of[ns_r], const_of[act_r],
                                 arg_base if args else r, argc)))
            else:
                instrs.append(IRInstruction(
                    "CALL", (r, fid, arg_base if args else r, argc)))
            wrote(r)
            stack.append(r)
        elif kind == "switch":
            disc = stack.pop()
            t = temp_block(3)
            for vkind, vval, target in arg:
                if vkind == "default":
                    fixups.append((len(instrs), target))
                    instrs.append(IRInstruction("JMP", (0,)))
                    continue
                if vkind == "text":
                    instrs.append(IRInstruction("LOAD_TEXT", (t, vval)))
                    instrs.append(IRInstruction("TEXT_EQ", (t + 2, disc, t)))
                else:
                    if vval >= 0:
                        instrs.append(IRInstruction("U64_CONST", (t, vval)))
                    else:
                        instrs.append(IRInstruction("U64_CONST", (t, 0)))
                        instrs.append(IRInstruction("U64_CONST", (t + 1, -vval)))
                        instrs.append(IRInstruction("I64_SUB", (t, t, t + 1)))
                    instrs.append(IRInstruction("I64_EQ", (t + 2, disc, t)))
                fixups.append((len(instrs), target))
                instrs.append(IRInstruction("JMP_IF", (t + 2, 0)))
        elif kind == "try":
            slot = slot_reg(depths[idx])
            fixups.append((len(instrs), arg))
            instrs.append(IRInstruction("TRY", (slot, 0)))
        elif kind == "endtry":
            instrs.append(IRInstruction("TRY_END", ()))
        elif kind == "pushfid":
            r = push_reg()
            instrs.append(IRInstruction("U64_CONST", (r, arg)))
            wrote(r)
            stack.append(r)
        elif kind == "callv":
            argc = arg
            fid_r = stack.pop()
            args = [stack.pop() for _ in range(argc)][::-1]
            if args and args == list(range(args[0], args[0] + argc)):
                arg_base = args[0]
            elif args:
                arg_base = temp_block(argc)
                for i, src in enumerate(args):
                    instrs.append(IRInstruction("MOV", (arg_base + i, src)))
            r = push_reg()
            instrs.append(IRInstruction(
                "CALL_IND", (r, fid_r, arg_base if args else r, argc)))
            wrote(r)
            stack.append(r)
        elif kind == "jmp":
            fixups.append((len(instrs), arg))
            instrs.append(IRInstruction("JMP", (0,)))
        elif kind == "jif":
            cond = stack.pop()
            fixups.append((len(instrs), arg))
            instrs.append(IRInstruction("JMP_IF", (cond, 0)))
        elif kind == "lst":
            r = push_reg()
            instrs.append(IRInstruction("LIST_NEW", (r,)))
            wrote(r)
            stack.append(r)
        elif kind == "map":
            r = push_reg()
            instrs.append(IRInstruction("MAP_NEW", (r,)))
            wrote(r)
            stack.append(r)
        elif kind == "bnew":
            r = push_reg()
            instrs.append(IRInstruction("TEXT_BUILDER_NEW", (r,)))
            wrote(r)
            stack.append(r)
        elif kind == "badd":
            value = stack.pop()
            instrs.append(IRInstruction("TEXT_BUILDER_ADD", (stack[-1], value)))
        elif kind == "psh":
            value = stack.pop()
            instrs.append(IRInstruction("LIST_PUSH", (stack[-1], value)))
        elif kind == "lset":
            value = stack.pop()
            index = stack.pop()
            instrs.append(IRInstruction("LIST_SET", (stack[-1], index, value)))
        elif kind == "get":
            index = stack.pop()
            lst = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("LIST_GET", (r, lst, index)))
            wrote(r)
            stack.append(r)
        elif kind == "len":
            lst = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("LIST_LEN", (r, lst)))
            wrote(r)
            stack.append(r)
        elif kind == "set":
            value = stack.pop()
            key = stack.pop()
            instrs.append(IRInstruction("MAP_SET", (stack[-1], key, value)))
        elif kind == "mget":
            key = stack.pop()
            mp = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("MAP_GET", (r, mp, key)))
            wrote(r)
            stack.append(r)
        elif kind == "has":
            key = stack.pop()
            mp = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("MAP_HAS", (r, mp, key)))
            wrote(r)
            stack.append(r)
        elif kind == "mgetlit":
            mp = stack.pop()
            t = temp_block(1)
            instrs.append(IRInstruction("LOAD_TEXT", (t, arg)))
            r = push_reg()
            instrs.append(IRInstruction("MAP_GET", (r, mp, t)))
            wrote(r)
            stack.append(r)
        elif kind == "msetlit":
            value = stack.pop()
            t = temp_block(1)
            instrs.append(IRInstruction("LOAD_TEXT", (t, arg)))
            instrs.append(IRInstruction("MAP_SET", (stack[-1], t, value)))
        elif kind == "mhaslit":
            mp = stack.pop()
            t = temp_block(1)
            instrs.append(IRInstruction("LOAD_TEXT", (t, arg)))
            r = push_reg()
            instrs.append(IRInstruction("MAP_HAS", (r, mp, t)))
            wrote(r)
            stack.append(r)
        elif kind == "mdellit":
            t = temp_block(1)
            instrs.append(IRInstruction("LOAD_TEXT", (t, arg)))
            instrs.append(IRInstruction("MAP_DEL", (stack[-1], t)))
        elif kind == "xeq":
            b = stack.pop()
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_EQ", (r, a, b)))
            wrote(r)
            stack.append(r)
        elif kind == "not":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("I64_NOT", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "pop":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("LIST_POP", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "rev":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("LIST_REV", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "mlen":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("MAP_LEN", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "mvals":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("MAP_VALUES", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "mkeys":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("MAP_KEYS", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "fold":
            fid_r = stack.pop()
            init_r = stack.pop()
            list_r = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction(
                "FOLD", (r, list_r, init_r, fid_r)))
            wrote(r)
            stack.append(r)
        elif kind == "sum":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("LIST_SUM", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "mdel":
            key = stack.pop()
            a = stack.pop()
            instrs.append(IRInstruction("MAP_DEL", (a, key)))
            stack.append(a)
        elif kind == "sort":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("LIST_SORT", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "split":
            sep = stack.pop()
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_SPLIT", (r, a, sep)))
            wrote(r)
            stack.append(r)
        elif kind == "tlen":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_LEN", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "tchar":
            i = stack.pop()
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_CHAR", (r, a, i)))
            wrote(r)
            stack.append(r)
        elif kind == "tslice":
            hi = stack.pop()
            lo = stack.pop()
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_SLICE", (r, a, lo, hi)))
            wrote(r)
            stack.append(r)
        elif kind == "cat":
            b = stack.pop()
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_CONCAT", (r, a, b)))
            wrote(r)
            stack.append(r)
        elif kind == "join":
            sep = stack.pop()
            lst = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_JOIN", (r, lst, sep)))
            wrote(r)
            stack.append(r)
        elif kind == "str":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("U64_TO_TOKEN", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "esc":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_ESCAPE_HTML", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "val":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("RESULT_VALUE", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "txt":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TOKEN_TO_TEXT", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "num":
            a = stack.pop()
            r = push_reg()
            instrs.append(IRInstruction("TEXT_TO_U64", (r, a)))
            wrote(r)
            stack.append(r)
        elif kind == "trp":
            instrs.append(IRInstruction("TRAP", (arg,)))
        elif kind == "ret":
            instrs.append(IRInstruction("RET", (stack.pop(),)))
    for pos, target in fixups:
        instrs[pos] = IRInstruction(
            instrs[pos].name,
            instrs[pos].operands[:-1] + (item_instr_index[target],))
    register_count = max(16, next_temp[0], STACK_BASE + total_slots)
    return ProgramIR(register_count, tuple(instrs))

def parse_nxs(text: str):
    """Single-function source -> (ProgramIR, constants)."""
    items, pool = _tokenize_items(text)
    if any(kind == "fndef" for kind, _ in items):
        raise NxError(-1, text, "single-function source",
                      "fn markers present",
                      ("use compile_nxs_module() or compile_nxs_package()",))
    return _compile_item_list(items, 0), tuple(pool)


def parse_nxs_module(text: str):
    """Multi-function source -> ([(fid, argc, ProgramIR)], constants).

    Layout: main items first (function 0, argc 0), then one section per
    `fn<id>.<argc>` marker.
    """
    items, pool = _tokenize_items(text)
    sections: list = [(0, 0, [])]
    for kind, arg in items:
        if kind == "fndef":
            fid, argc = arg
            if any(fid == existing for existing, _, _ in sections):
                raise NxError(-1, text, "unique function ids",
                              f"fn{fid} twice", ())
            if argc > 16:
                raise NxError(-1, text, "argc <= 16", str(argc), ())
            sections.append((fid, argc, []))
        else:
            sections[-1][2].append((kind, arg))
    compiled = [
        (fid, argc, _compile_item_list(section_items, argc))
        for fid, argc, section_items in sections
    ]
    return compiled, tuple(pool)


def compile_nxs(text: str, *, registry_path=None) -> bytes:
    from chax_pl_compiler import compile_program_ir
    ir, pool = parse_nxs(text)
    if pool:
        raise NxError(-1, text, "CXB1 program without string literals",
                      f"{len(pool)} literals",
                      ("use compile_nxs_package() so literals land in a CXP1 pool",))
    return compile_program_ir(ir, registry_path=registry_path)


def compile_nxs_package(text: str, *, registry_path=None) -> bytes:
    """Compile to a CXP1 package: entry function 0 plus a UTF8 constant
    pool holding the source's string literals. Multi-function sources
    (fn markers) are supported."""
    from chax_pl_compiler import (ConstantIR, FunctionIR, ModuleIR,
                                  PackageIR, compile_package_ir)
    from chax_pl_data import TYPE_UTF8
    sections, pool = parse_nxs_module(text)
    package = PackageIR(
        module=ModuleIR(
            entry_function_id=0,
            functions=tuple(
                FunctionIR(fid, argc, ir.register_count, ir.instructions)
                for fid, argc, ir in sections
            ),
        ),
        constants=tuple(
            ConstantIR(i, TYPE_UTF8, value) for i, value in enumerate(pool)
        ),
    )
    return compile_package_ir(package, registry_path=registry_path)


def compile_nxs_module(text: str, *, registry_path=None) -> bytes:
    """Compile a multi-function source to a CXM1 module (no literals)."""
    from chax_pl_compiler import FunctionIR, ModuleIR, compile_module_ir
    sections, pool = parse_nxs_module(text)
    if pool:
        raise NxError(-1, text, "CXM1 module without string literals",
                      f"{len(pool)} literals",
                      ("use compile_nxs_package()",))
    module = ModuleIR(
        entry_function_id=0,
        functions=tuple(
            FunctionIR(fid, argc, ir.register_count, ir.instructions)
            for fid, argc, ir in sections
        ),
    )
    return compile_module_ir(module, registry_path=registry_path)
