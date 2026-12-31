"""CHA-X/NX dictionary layer (NX-D) — idiom compression for NX v0.

Macros are versioned, parameterized statement sequences mined from the
CHA-X/PL corpus (see mine results in NX_DICT.md). An NX-D program uses
`§<id>:<p1>,<p2>,...` statements; expansion yields canonical NX v0 text,
which then compiles through the unchanged NX -> IR -> CXB1 path.
The checksum covers the compressed text as written.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from chax_pl_compiler import IRInstruction, ProgramIR
from nx import NxError, checksum, parse_nx, with_checksum

DICT_VERSION = 1

# Template operands: int = literal, ("h", i) = hole filled by parameter i.
@dataclass(frozen=True)
class Macro:
    macro_id: int
    name: str
    params: int
    template: tuple  # tuple[tuple[str, tuple]]


MACROS = (
    Macro(0, "cap_verify_ret", 5, (
        ("CAP_CALL", (("h", 0), ("h", 1), ("h", 2), ("h", 3), ("h", 4))),
        ("VERIFY", (("h", 0),)),
        ("RET", (("h", 0),)),
    )),
    Macro(1, "ret_const", 2, (
        ("U64_CONST", (("h", 0), ("h", 1))),
        ("RET", (("h", 0),)),
    )),
    Macro(2, "const_pair_add", 5, (
        ("U64_CONST", (("h", 0), ("h", 1))),
        ("U64_CONST", (("h", 2), ("h", 3))),
        ("I64_ADD", (("h", 4), ("h", 0), ("h", 2))),
    )),
    Macro(3, "load2_token_eq_ret", 5, (
        ("LOAD_CONST", (("h", 0), ("h", 1))),
        ("LOAD_CONST", (("h", 2), ("h", 3))),
        ("TOKEN_EQ", (("h", 4), ("h", 0), ("h", 2))),
        ("RET", (("h", 4),)),
    )),
    Macro(4, "call_ret", 4, (
        ("CALL", (("h", 0), ("h", 1), ("h", 2), ("h", 3))),
        ("RET", (("h", 0),)),
    )),
)
BY_ID = {m.macro_id: m for m in MACROS}


def dictionary_json() -> dict:
    return {
        "nx_dict_version": DICT_VERSION,
        "macros": [
            {"id": m.macro_id, "name": m.name, "params": m.params,
             "template": [[name, [list(o) if isinstance(o, tuple) else o for o in ops]]
                          for name, ops in m.template]}
            for m in MACROS
        ],
    }


def _fill(ops, params):
    return tuple(params[o[1]] if isinstance(o, tuple) else o for o in ops)


def expand_macro(macro: Macro, params: tuple, at: int, stmt: str) -> list:
    if len(params) != macro.params:
        raise NxError(at, stmt, f"macro §{macro.macro_id} with {macro.params} params",
                      f"{len(params)} params", ())
    return [IRInstruction(name, _fill(ops, params)) for name, ops in macro.template]


def parse_nxd(text: str) -> ProgramIR:
    """Parse NX-D text: expand § macros, delegate the rest to NX v0 parsing
    by re-serializing through canonical NX (keeps one validation path)."""
    if "#" not in text:
        raise NxError(-1, text, "'#<chk>' checksum suffix", "missing", (with_checksum(text),))
    body, chk = text.rsplit("#", 1)
    if chk != checksum(body):
        want = checksum(body)
        raise NxError(-1, text, f"checksum {want}", chk, (body + "#" + want,))
    parts = body.split(";")
    if parts[0] != "x1":
        raise NxError(-1, parts[0], "header 'x1'", parts[0], ())
    # Expand macros into NX statements, keep plain statements as-is, then
    # run the whole thing through parse_nx for a single canonical validation.
    from nx import decompile_ir  # local import to avoid cycle at module load
    expanded_stmts: list[str] = []
    plain: list[str] = []
    # We expand at IR level: parse plain segments via a synthetic program is
    # complex; instead expand macros textually using their NX spellings.
    out: list[str] = []
    for at, stmt in enumerate(parts[1:]):
        if stmt.startswith("§"):
            head, _, rest = stmt[1:].partition(":")
            try:
                mid = int(head)
            except ValueError:
                raise NxError(at, stmt, "macro id after §", head, ())
            macro = BY_ID.get(mid)
            if macro is None:
                raise NxError(at, stmt, "known macro id", str(mid),
                              tuple(f"§{m.macro_id} {m.name}" for m in MACROS))
            params = tuple(int(p) for p in rest.split(",")) if rest else ()
            instrs = expand_macro(macro, params, at, stmt)
            tmp = decompile_ir(ProgramIR(256, tuple(instrs)))
            out.extend(tmp.split("#")[0].split(";")[1:])
        else:
            out.append(stmt)
    return parse_nx(with_checksum("x1;" + ";".join(out)))


def compile_nxd(text: str, *, registry_path=None) -> bytes:
    from chax_pl_compiler import compile_program_ir
    return compile_program_ir(parse_nxd(text), registry_path=registry_path)


def _match_at(instrs, i, macro):
    if i + len(macro.template) > len(instrs):
        return None
    params: dict[int, int] = {}
    for off, (name, tops) in enumerate(macro.template):
        ins = instrs[i + off]
        if ins.name != name or len(ins.operands) != len(tops):
            return None
        for op, top in zip(ins.operands, tops):
            if isinstance(top, tuple):
                h = top[1]
                if h in params and params[h] != op:
                    return None
                params[h] = op
            elif op != top:
                return None
    if len(params) != macro.params:
        return None
    return tuple(params[h] for h in range(macro.params))


def compress_ir(program: ProgramIR) -> str:
    """Greedy longest-match compression of an IR program into NX-D text."""
    from nx import decompile_ir
    instrs = list(program.instructions)
    out: list[str] = []
    i = 0
    ordered = sorted(MACROS, key=lambda m: -len(m.template))
    while i < len(instrs):
        hit = None
        for m in ordered:
            p = _match_at(instrs, i, m)
            if p is not None:
                hit = (m, p)
                break
        if hit:
            m, p = hit
            out.append(f"§{m.macro_id}:" + ",".join(str(x) for x in p))
            i += len(m.template)
        else:
            single = decompile_ir(ProgramIR(program.register_count, (instrs[i],)))
            out.append(single.split("#")[0].split(";")[1])
            i += 1
    return with_checksum("x1;" + ";".join(out))
