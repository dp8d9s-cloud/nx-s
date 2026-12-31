"""CHA-X/NX v0 — AI-facing dense surface language for CHA-X/PL.

NX text -> ProgramIR -> CXB1 bytecode (via chax_pl_compiler).
Grammar: NX_GRAMMAR.md. Human readability is not a design goal;
auditability is provided by decompile_ir() (IR -> canonical NX).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from chax_pl_compiler import IRInstruction, ProgramIR, compile_program_ir

B36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def checksum(body: str) -> str:
    v = sum(body.encode("utf-8")) % 1296
    return B36[v // 36] + B36[v % 36]


def with_checksum(body: str) -> str:
    return body + "#" + checksum(body)


@dataclass(frozen=True)
class NxError(Exception):
    at: int            # statement index, -1 = header/checksum level
    stmt: str
    expected: str
    got: str
    fix: tuple = field(default_factory=tuple)

    def __str__(self) -> str:
        return (f"NXE@{self.at}: stmt={self.stmt!r} expected={self.expected} "
                f"got={self.got!r} fix={list(self.fix)}")


# symbol -> (IR name, operand count, pattern kind)
# kinds: 'ops' = comma operands, 'const' = K<d>=<n>
_SPECS = {
    "M": ("MOV", 2), "+": ("I64_ADD", 3), "-": ("I64_SUB", 3),
    "*": ("I64_MUL", 3), "/": ("I64_DIV", 3), "=": ("I64_EQ", 3),
    "<": ("I64_LT", 3), "~": ("TOKEN_EQ", 3), "!": ("TOKEN_TO_U64", 2),
    "L": ("LOAD_CONST", 2), "J": ("JMP", 1), "?": ("JMP_IF", 2),
    "F": ("CALL", 4), "R": ("RET", 1), "C": ("CAP_CALL", 5),
    "V": ("VERIFY", 1), "P": ("CHECKPOINT", 1), "T": ("TRAP", 1),
    "c": ("RESULT_CODE", 2), "f": ("RESULT_CONFIDENCE", 2),
    "g": ("RESULT_DELTA_GET", 3),
}
_BY_NAME = {v[0]: k for k, v in _SPECS.items()}
_NUM = re.compile(r"^(0|[1-9][0-9]*)$")


def _num(tok: str, at: int, stmt: str) -> int:
    if not _NUM.match(tok):
        raise NxError(at, stmt, "canonical decimal (no leading zeros)", tok,
                      ("rewrite as plain decimal without leading zeros",))
    return int(tok)


def parse_nx(text: str) -> ProgramIR:
    if "#" not in text:
        raise NxError(-1, text, "'#<chk>' checksum suffix", "missing",
                      (with_checksum(text),))
    body, chk = text.rsplit("#", 1)
    want = checksum(body)
    if chk != want:
        raise NxError(-1, text, f"checksum {want}", chk,
                      (body + "#" + want,))
    parts = body.split(";")
    if parts[0] != "x1":
        raise NxError(-1, parts[0], "header 'x1'", parts[0], ("use header 'x1'",))
    instrs: list[IRInstruction] = []
    max_reg = -1
    for at, stmt in enumerate(parts[1:]):
        if stmt == "":
            raise NxError(at, stmt, "statement", "empty", ("remove empty statement",))
        sym = stmt[0]
        if sym == "P":
            # CHECKPOINT takes a u64 id in the ISA; bare P means id 0.
            cid = _num(stmt[1:], at, stmt) if len(stmt) > 1 else 0
            instrs.append(IRInstruction("CHECKPOINT", (cid,)))
            continue
        if sym == "K":
            m = re.fullmatch(r"K([0-9]+)=([0-9]+)", stmt)
            if not m:
                raise NxError(at, stmt, "K<dst>=<value>", stmt, ("K0=7 form",))
            d, n = _num(m.group(1), at, stmt), _num(m.group(2), at, stmt)
            instrs.append(IRInstruction("U64_CONST", (d, n)))
            max_reg = max(max_reg, d)
            continue
        spec = _SPECS.get(sym)
        if spec is None:
            near = tuple(s for s in _SPECS if s.lower() == sym.lower())
            raise NxError(at, stmt, "known operator symbol", sym,
                          tuple(f"did you mean '{s}'?" for s in near) or ("see NX_GRAMMAR.md symbol table",))
        name, argc = spec
        toks = stmt[1:].split(",") if len(stmt) > 1 else []
        if len(toks) != argc:
            raise NxError(at, stmt, f"{name} with {argc} operands", f"{len(toks)} operands",
                          (f"{sym}" + ",".join(["0"] * argc),))
        ops = tuple(_num(t, at, stmt) for t in toks)
        instrs.append(IRInstruction(name, ops))
        # register-bearing operands per instruction (conservative: all except
        # jump targets / ids are counted by position rules below)
        reg_positions = {
            "MOV": (0, 1), "I64_ADD": (0, 1, 2), "I64_SUB": (0, 1, 2),
            "I64_MUL": (0, 1, 2), "I64_DIV": (0, 1, 2), "I64_EQ": (0, 1, 2),
            "I64_LT": (0, 1, 2), "TOKEN_EQ": (0, 1, 2), "TOKEN_TO_U64": (0, 1),
            "LOAD_CONST": (0,), "JMP": (), "JMP_IF": (0,), "CALL": (0, 2),
            "RET": (0,), "CAP_CALL": (0, 3), "VERIFY": (0,), "CHECKPOINT": (),
            "TRAP": (), "RESULT_CODE": (0, 1), "RESULT_CONFIDENCE": (0, 1),
            "RESULT_DELTA_GET": (0, 1),
        }[name]
        for p in reg_positions:
            max_reg = max(max_reg, ops[p])
    if not instrs:
        raise NxError(-1, body, "at least one statement", "none", ())
    return ProgramIR(max_reg + 1, tuple(instrs))


def compile_nx(text: str, *, registry_path: str | Path | None = None) -> bytes:
    return compile_program_ir(parse_nx(text), registry_path=registry_path)


def decompile_ir(program: ProgramIR) -> str:
    out = ["x1"]
    for ins in program.instructions:
        if ins.name == "U64_CONST":
            out.append(f"K{ins.operands[0]}={ins.operands[1]}")
        else:
            sym = _BY_NAME[ins.name]
            out.append(sym + ",".join(str(o) for o in ins.operands))
    return with_checksum(";".join(out))
