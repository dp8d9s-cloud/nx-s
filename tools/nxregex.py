"""nxregex — linear-time regular expressions for NX-S (v2.14).

A Thompson NFA simulation: states are tracked in parallel, never
backtracked, so matching is O(text x states) and catastrophic
backtracking (ReDoS) is impossible by construction. That is the
security point: the pattern language is deliberately a subset of
mainstream regex, and anything outside it is a compile error —
callers trap, never silently mis-match.

Supported: literals, '.', classes [abc] [a-z] [^...], escapes
\\d \\w \\s \\D \\W \\S \\n \\t \\r and escaped literals, anchors
^ $, groups (...), alternation |, quantifiers * + ? {n} {n,} {n,m}
with bounds <= 1000 and a compiled-size cap. No backreferences,
no lookarounds, no lazy quantifiers.
"""
from __future__ import annotations


class RxError(Exception):
    pass


_MAX_PATTERN = 128
_MAX_INSTR = 2048
_MAX_REPEAT = 1000

_DIGITS = (("0", "9"),)
_WORD = (("0", "9"), ("A", "Z"), ("a", "z"))
_WORD_CHARS = frozenset("_")
_SPACE = frozenset(" \t\n\r\x0b\x0c")


def _class_pred(spec):
    """spec: (ranges, chars, classes, negated) -> code-point predicate."""
    ranges, chars, classes, negated = spec

    def pred(ch: str) -> bool:
        hit = ch in chars
        if not hit:
            for lo, hi in ranges:
                if lo <= ch <= hi:
                    hit = True
                    break
        if not hit:
            for cls, cls_neg in classes:
                if cls == "d":
                    inside = "0" <= ch <= "9"
                elif cls == "w":
                    inside = ("0" <= ch <= "9" or "A" <= ch <= "Z"
                              or "a" <= ch <= "z" or ch == "_")
                else:  # "s"
                    inside = ch in _SPACE
                if inside != cls_neg:
                    hit = True
                    break
        return hit != negated

    return pred


def _char_pred(ch: str):
    return lambda c: c == ch


class _Parser:
    def __init__(self, pattern: str):
        if len(pattern) > _MAX_PATTERN:
            raise RxError("pattern too long")
        self.s = pattern
        self.i = 0

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else ""

    def parse(self):
        node = self.alt()
        if self.i != len(self.s):
            raise RxError(f"unexpected {self.s[self.i]!r} at {self.i}")
        return node

    def alt(self):
        parts = [self.concat()]
        while self.peek() == "|":
            self.i += 1
            parts.append(self.concat())
        return parts[0] if len(parts) == 1 else ("alt", parts)

    def concat(self):
        items = []
        while self.i < len(self.s) and self.peek() not in "|)":
            items.append(self.repeat())
        return ("seq", items)

    def repeat(self):
        node = self.atom()
        ch = self.peek()
        if ch in ("*", "+", "?"):
            self.i += 1
            lo, hi = {"*": (0, None), "+": (1, None), "?": (0, 1)}[ch]
            return self._expand(node, lo, hi)
        if ch == "{":
            j = self.s.find("}", self.i)
            if j == -1:
                raise RxError("unterminated {")
            body = self.s[self.i + 1:j]
            if "," in body:
                a, b = body.split(",", 1)
                lo = int(a) if a else 0
                hi = int(b) if b else None
            else:
                lo = hi = int(body) if body else -1
            if lo < 0 or lo > _MAX_REPEAT or (hi is not None
                                             and (hi < lo or hi > _MAX_REPEAT)):
                raise RxError("bad repeat bounds")
            self.i = j + 1
            return self._expand(node, lo, hi)
        return node

    def _expand(self, node, lo, hi):
        if hi is None:
            if lo == 0:
                return ("star", node)
            parts = [node] * (lo - 1) + [("plus", node)]
        else:
            parts = [node] * lo + [("opt", node) for _ in range(hi - lo)]
        if not parts:
            return ("seq", [])
        return parts[0] if len(parts) == 1 else ("seq", parts)

    def atom(self):
        ch = self.s[self.i]
        if ch == "(":
            self.i += 1
            node = self.alt()
            if self.peek() != ")":
                raise RxError("unterminated group")
            self.i += 1
            return node
        if ch == "[":
            return ("pred", self._class())
        if ch == ".":
            self.i += 1
            return ("pred", _class_pred(((), frozenset(), (), True)))
        if ch == "^":
            self.i += 1
            return ("bol",)
        if ch == "$":
            self.i += 1
            return ("eol",)
        if ch == "\\":
            self.i += 1
            return self._escape(in_class=False)
        if ch in "*+?{":
            raise RxError(f"quantifier without atom at {self.i}")
        self.i += 1
        return ("pred", _char_pred(ch))

    def _escape(self, in_class: bool):
        if self.i >= len(self.s):
            raise RxError("trailing backslash")
        ch = self.s[self.i]
        self.i += 1
        if ch in "dwsDWS":
            name = ch.lower()
            neg = ch.isupper()
            if in_class:
                return ("class", name, neg)
            return ("pred", _class_pred(((), frozenset(), ((name, neg),), False)))
        literal = {"n": "\n", "t": "\t", "r": "\r"}.get(ch, ch)
        if in_class:
            return ("char", literal)
        return ("pred", _char_pred(literal))

    def _class(self):
        # self.s[self.i] == '['
        self.i += 1
        negated = False
        if self.peek() == "^":
            negated = True
            self.i += 1
        ranges, chars, classes = [], set(), []
        first = True
        while True:
            if self.i >= len(self.s):
                raise RxError("unterminated class")
            if self.s[self.i] == "]" and not first:
                self.i += 1
                break
            first = False
            if self.s[self.i] == "\\":
                self.i += 1
                node = self._escape(in_class=True)
                if node[0] == "class":
                    classes.append((node[1], node[2]))
                    continue
                lo = node[1]
            else:
                lo = self.s[self.i]
                self.i += 1
            if (self.peek() == "-" and self.i + 1 < len(self.s)
                    and self.s[self.i + 1] != "]"):
                self.i += 1
                hi = self.s[self.i]
                if hi == "\\":
                    self.i += 1
                    node = self._escape(in_class=True)
                    if node[0] != "char":
                        raise RxError("bad range end")
                    hi = node[1]
                else:
                    self.i += 1
                if hi < lo:
                    raise RxError("range out of order")
                ranges.append((lo, hi))
            else:
                chars.add(lo)
        return _class_pred((tuple(ranges), frozenset(chars),
                            tuple(classes), negated))


def _emit(node, code: list):
    """Append NFA instructions; return (start_pc, outs) where outs are
    (pc, operand_index) slots to patch with the continuation pc."""
    kind = node[0]
    if kind == "pred":
        pc = len(code)
        code.append(["char", node[1], None])
        return pc, [(pc, 2)]
    if kind == "bol" or kind == "eol":
        pc = len(code)
        code.append([kind, None])
        return pc, [(pc, 1)]
    if kind == "seq":
        if not node[1]:
            pc = len(code)
            code.append(["jmp", None])
            return pc, [(pc, 1)]
        start, outs = _emit(node[1][0], code)
        for sub in node[1][1:]:
            s2, o2 = _emit(sub, code)
            for pc, slot in outs:
                code[pc][slot] = s2
            outs = o2
        return start, outs
    if kind == "alt":
        starts, outs = [], []
        for sub in node[1]:
            s, o = _emit(sub, code)
            starts.append(s)
            outs.extend(o)
        pc = len(code)
        # chain of splits
        start = starts[-1]
        for s in reversed(starts[:-1]):
            p = len(code)
            code.append(["split", s, start])
            start = p
        return start, outs
    if kind == "star":
        s, o = _emit(node[1], code)
        pc = len(code)
        code.append(["split", s, None])
        for p, slot in o:
            code[p][slot] = pc
        return pc, [(pc, 2)]
    if kind == "plus":
        s, o = _emit(node[1], code)
        pc = len(code)
        code.append(["split", s, None])
        for p, slot in o:
            code[p][slot] = pc
        return s, [(pc, 2)]
    if kind == "opt":
        s, o = _emit(node[1], code)
        pc = len(code)
        code.append(["split", s, None])
        return pc, o + [(pc, 2)]
    raise RxError(f"bad node {kind}")


def compile_pattern(pattern: str):
    ast = _Parser(pattern).parse()
    code: list = []
    start, outs = _emit(ast, code)
    match_pc = len(code)
    code.append(["match"])
    for pc, slot in outs:
        code[pc][slot] = match_pc
    if len(code) > _MAX_INSTR:
        raise RxError("pattern compiles too large")
    return start, [tuple(inst) for inst in code]


def _closure(code, states: dict, pc: int, start: int, pos: int, n: int):
    stack = [pc]
    while stack:
        p = stack.pop()
        if p in states and states[p] <= start:
            continue
        if p not in states or start < states[p]:
            states[p] = start
        inst = code[p]
        op = inst[0]
        if op == "split":
            stack.append(inst[1])
            stack.append(inst[2])
        elif op == "jmp":
            stack.append(inst[1])
        elif op == "bol":
            if pos == 0:
                stack.append(inst[1])
        elif op == "eol":
            if pos == n:
                stack.append(inst[1])


_CACHE: dict = {}


def _compile_cached(pattern: str):
    hit = _CACHE.get(pattern)
    if hit is None:
        if len(_CACHE) >= 64:
            _CACHE.clear()
        hit = compile_pattern(pattern)
        _CACHE[pattern] = hit
    return hit


def search(pattern: str, text: str) -> int:
    """Leftmost match start (code-point index) or -1."""
    start_pc, code = _compile_cached(pattern)
    cps = list(text)
    n = len(cps)
    states: dict[int, int] = {}
    best = None
    for pos in range(n + 1):
        _closure(code, states, start_pc, pos, pos, n)
        for p, s in states.items():
            if code[p][0] == "match" and (best is None or s < best):
                best = s
        if best is not None:
            states = {p: s for p, s in states.items() if s <= best}
            if all(s >= best for s in states.values()):
                return best
        if pos == n:
            break
        ch = cps[pos]
        nxt: dict[int, int] = {}
        for p, s in states.items():
            inst = code[p]
            if inst[0] == "char" and inst[1](ch):
                _closure(code, nxt, inst[2], s, pos + 1, n)
        states = nxt
    return best if best is not None else -1
