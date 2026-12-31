"""nxdis — NX-S disassembler.

The surface syntax is for machines; this tool exists so the human owner
can audit what a program actually does. Input: a .cxp1 package (or a raw
CXB1 program). Output: a readable per-function listing with constant
pool values annotated inline.

Usage: python3 nxdis.py <file.cxp1> [fn_id]
"""
from __future__ import annotations

import sys

from chax_pl_bytecode import OP_SPECS, decode_program
from chax_pl_package import decode_package


def _fmt_operands(name, operands, kinds, pool):
    parts = []
    for value, kind in zip(operands, kinds):
        if kind == "reg":
            parts.append(f"r{value}")
        elif kind == "const":
            shown = pool.get(value, "?") if pool else "?"
            text = str(shown)
            if len(text) > 60:
                text = text[:57] + "..."
            parts.append(f"#{value}={text!r}")
        else:
            parts.append(str(value))
    return ", ".join(parts)


def disassemble(data: bytes, only_fn: int | None = None) -> str:
    lines = []
    if data[:4] == b"CXP1":
        package = decode_package(data, allowed_capabilities={(7, 1)},
                                 allow_entry_args=True)
        pool = package.constants.as_dict()
        functions = package.module.functions
        lines.append(f"package: {len(functions)} functions, "
                     f"{len(pool)} constants, entry fn"
                     f"{package.module.entry_function_id}")
    else:
        program = decode_program(data)
        pool = {}
        functions = [type("F", (), {"function_id": 0, "arg_count": 0,
                                    "program": program})()]
        lines.append("raw program (single function)")
    for fn in functions:
        if only_fn is not None and fn.function_id != only_fn:
            continue
        prog = fn.program
        lines.append("")
        lines.append(f"== fn{fn.function_id} argc={fn.arg_count} "
                     f"regs={prog.register_count} "
                     f"instrs={len(prog.instructions)} ==")
        for i, ins in enumerate(prog.instructions):
            name, kinds = OP_SPECS[ins.opcode]
            ops = _fmt_operands(name, ins.operands, kinds, pool)
            lines.append(f"  {i:4d}  {name:<18} {ops}")
    return "\n".join(lines) + "\n"


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    data = open(argv[1], "rb").read()
    only = int(argv[2]) if len(argv) > 2 else None
    print(disassemble(data, only), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
