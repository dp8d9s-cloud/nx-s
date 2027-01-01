from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Iterable, Tuple

MAGIC = b"CXB1"
VERSION = 1

# name, operand kinds
OP_SPECS = {
    0x00: ("NOP", ()),
    0x01: ("U64_CONST", ("reg", "u64")),
    0x02: ("MOV", ("reg", "reg")),
    0x03: ("LOAD_CONST", ("reg", "const")),
    0x10: ("I64_ADD", ("reg", "reg", "reg")),
    0x11: ("I64_SUB", ("reg", "reg", "reg")),
    0x12: ("I64_MUL", ("reg", "reg", "reg")),
    0x13: ("I64_DIV", ("reg", "reg", "reg")),
    0x14: ("I64_EQ", ("reg", "reg", "reg")),
    0x15: ("I64_LT", ("reg", "reg", "reg")),
    0x16: ("TOKEN_EQ", ("reg", "reg", "reg")),
    0x17: ("TOKEN_TO_U64", ("reg", "reg")),
    # v2.5 extension (local revival draft): truncating modulo, the pair of
    # I64_DIV. Games and hashing synthesize it constantly, so it earns an
    # opcode. Semantics: lhs - trunc_div(lhs, rhs) * rhs; rhs == 0 traps.
    0x18: ("I64_MOD", ("reg", "reg", "reg")),
    # v2.8 extension (local revival draft): comparisons, logic, bitwise.
    0x19: ("I64_NE", ("reg", "reg", "reg")),
    0x1A: ("I64_LE", ("reg", "reg", "reg")),
    0x1B: ("I64_NOT", ("reg", "reg")),
    0x1C: ("I64_AND", ("reg", "reg", "reg")),
    0x1D: ("I64_OR", ("reg", "reg", "reg")),
    0x1E: ("I64_XOR", ("reg", "reg", "reg")),
    0x1F: ("I64_SHL", ("reg", "reg", "reg")),
    # v2.6 extension (local revival draft): TEXT inspection. Strict bounds:
    # any out-of-range index traps (fail-closed, no silent clamping).
    0x51: ("TEXT_LEN", ("reg", "reg")),
    0x52: ("TEXT_CHAR", ("reg", "reg", "reg")),
    0x53: ("TEXT_SLICE", ("reg", "reg", "reg", "reg")),
    # v2.7 extension (local revival draft): bulk list/text transforms.
    0x54: ("LIST_SORT", ("reg", "reg")),
    0x55: ("TEXT_SPLIT", ("reg", "reg", "reg")),
    # v2.8 extension (local revival draft): search, list tail ops, maps.
    0x56: ("TEXT_FIND", ("reg", "reg", "reg")),
    0x57: ("LIST_POP", ("reg", "reg")),
    0x58: ("LIST_REV", ("reg", "reg")),
    0x59: ("I64_SHR", ("reg", "reg", "reg")),
    0x5A: ("MAP_LEN", ("reg", "reg")),
    0x5B: ("MAP_DEL", ("reg", "reg")),
    # v2.9 extension (local revival draft): FLOAT (f64). F64_CONST's
    # operand is the IEEE-754 bit pattern carried as a u64.
    0x5C: ("F64_CONST", ("reg", "u64")),
    0x5D: ("F64_ADD", ("reg", "reg", "reg")),
    0x5E: ("F64_SUB", ("reg", "reg", "reg")),
    0x5F: ("F64_MUL", ("reg", "reg", "reg")),
    0x60: ("F64_DIV", ("reg", "reg", "reg")),
    0x61: ("F64_LT", ("reg", "reg", "reg")),
    0x62: ("F64_EQ", ("reg", "reg", "reg")),
    0x63: ("I64_TO_F64", ("reg", "reg")),
    0x64: ("F64_TO_I64", ("reg", "reg")),
    0x65: ("F64_SQRT", ("reg", "reg")),
    0x66: ("F64_TO_TEXT", ("reg", "reg")),
    # v2.10 extension (local revival draft): JSON.
    0x67: ("JSON_PARSE", ("reg", "reg")),
    0x68: ("JSON_STRINGIFY", ("reg", "reg")),
    # v2.11 extension (local revival draft): text sort.
    0x69: ("TEXT_SORT", ("reg", "reg")),
    # v2.12 extension (local revival draft): one-shot trap handlers.
    0x6A: ("TRY", ("reg", "target")),
    0x6B: ("TRY_END", ()),
    # v2.13 extension (local revival draft): indirect call.
    0x6C: ("CALL_IND", ("reg", "reg", "reg", "argc")),
    # v2.14 extension (local revival draft): linear-time regex search.
    0x6D: ("TEXT_REGEX_FIND", ("reg", "reg", "reg")),
    # v2.16 extension (local revival draft): text builder.
    0x6E: ("TEXT_BUILDER_NEW", ("reg",)),
    0x6F: ("TEXT_BUILDER_ADD", ("reg", "reg")),
    0x70: ("TEXT_BUILDER_FINISH", ("reg", "reg")),
    # v2.18 extension (local revival draft): indexed list write.
    0x71: ("LIST_SET", ("reg", "reg", "reg")),
    # v2.20 extension (local revival draft): bulk map access. Both
    # build a NEW list in insertion order; elements are references
    # (same aliasing rule as LIST_GET).
    0x72: ("MAP_VALUES", ("reg", "reg")),
    0x73: ("MAP_KEYS", ("reg", "reg")),
    # v2.21 extension (local revival draft): aggregation. FOLD is a
    # generic left fold over a list through an indirect call (the
    # callee must take exactly 2 arguments: accumulator, element);
    # LIST_SUM is the dedicated integer aggregate (int elements only,
    # like LIST_SORT). See spec/chax_pl_isa_v2_21_extension.json.
    0x74: ("FOLD", ("reg", "reg", "reg", "reg")),
    0x75: ("LIST_SUM", ("reg", "reg")),
    0x20: ("JMP", ("target",)),
    0x21: ("JMP_IF", ("reg", "target")),
    0x22: ("CALL", ("reg", "func", "reg", "argc")),
    0x23: ("RET", ("reg",)),
    0x30: ("CAP_CALL", ("reg", "namespace", "action", "reg", "argc")),
    0x31: ("VERIFY", ("reg",)),
    0x32: ("CHECKPOINT", ("u64",)),
    0x33: ("TRAP", ("u64",)),
    0x34: ("RESULT_CODE", ("reg", "reg")),
    0x35: ("RESULT_CONFIDENCE", ("reg", "reg")),
    0x36: ("RESULT_DELTA_GET", ("reg", "reg", "const")),
    # CHA-X/PL v2.1 EXTENSION (local revival draft, not in the v0.1 ISA):
    # data structures. See spec/chax_pl_isa_v2_1_extension.json.
    0x40: ("LIST_NEW", ("reg",)),
    0x41: ("LIST_PUSH", ("reg", "reg")),
    0x42: ("LIST_GET", ("reg", "reg", "reg")),
    0x43: ("LIST_LEN", ("reg", "reg")),
    0x44: ("MAP_NEW", ("reg",)),
    0x45: ("MAP_SET", ("reg", "reg", "reg")),
    0x46: ("MAP_GET", ("reg", "reg", "reg")),
    0x47: ("MAP_HAS", ("reg", "reg", "reg")),
    # CHA-X/PL v2.2 EXTENSION (local revival draft): token/string ops and
    # capability-result unwrapping. See spec/chax_pl_isa_v2_2_extension.json.
    0x48: ("TEXT_CONCAT", ("reg", "reg", "reg")),
    0x49: ("TEXT_JOIN", ("reg", "reg", "reg")),
    0x4A: ("U64_TO_TOKEN", ("reg", "reg")),
    0x4B: ("TEXT_ESCAPE_HTML", ("reg", "reg")),
    0x4C: ("RESULT_VALUE", ("reg", "reg")),
    0x4D: ("LOAD_TEXT", ("reg", "const")),
    0x4E: ("TEXT_EQ", ("reg", "reg", "reg")),
    0x4F: ("TOKEN_TO_TEXT", ("reg", "reg")),
    # CHA-X/PL v2.4 EXTENSION (local revival draft): strict TEXT -> u64
    # parse for web input. Digits only (1-19 chars, <= i64 max); anything
    # else traps. See spec/chax_pl_isa_v2_4_extension.json.
    0x50: ("TEXT_TO_U64", ("reg", "reg")),
}


@dataclass(frozen=True)
class Instruction:
    opcode: int
    operands: Tuple[int, ...] = ()


@dataclass(frozen=True)
class Program:
    register_count: int
    instructions: Tuple[Instruction, ...]


def _uleb128(value: int) -> bytes:
    if value < 0:
        raise ValueError("ULEB128 requires a non-negative integer")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _read_uleb128(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    for _ in range(10):
        if pos >= len(data):
            raise ValueError("truncated ULEB128")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, pos
        shift += 7
    raise ValueError("ULEB128 too long")


def verify_program(
    program: Program,
    allowed_capabilities: FrozenSet[tuple[int, int]] = frozenset(),
) -> None:
    if not 1 <= program.register_count <= 255:
        raise ValueError("register_count out of range")

    instruction_count = len(program.instructions)
    for pc, instruction in enumerate(program.instructions):
        spec = OP_SPECS.get(instruction.opcode)
        if spec is None:
            raise ValueError(f"unknown opcode 0x{instruction.opcode:02X}")

        kinds = spec[1]
        if len(instruction.operands) != len(kinds):
            raise ValueError(f"bad operand count at instruction {pc}")

        for index, (kind, value) in enumerate(zip(kinds, instruction.operands)):
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"operand {pc}:{index} must be a non-negative integer")
            if kind == "reg" and value >= program.register_count:
                raise ValueError(f"register out of range at {pc}:{index}")
            if kind == "target" and value >= instruction_count:
                raise ValueError(f"branch target out of range at instruction {pc}")
            if kind == "namespace" and value > 0xFF:
                raise ValueError("namespace out of range")
            if kind == "action" and value > 0xFF:
                raise ValueError("action out of range")
            if kind == "argc" and value > 0xFF:
                raise ValueError("argc out of range")
            if kind == "const" and value > 0xFFFF:
                raise ValueError("constant id out of range")

        if instruction.opcode == 0x30:
            _, namespace, action, arg_base, argc = instruction.operands
            if argc and arg_base + argc > program.register_count:
                raise ValueError("capability argument window exceeds register file")
            if (namespace, action) not in allowed_capabilities:
                raise ValueError("capability not allowlisted")


def encode_program(
    program: Program,
    allowed_capabilities: Iterable[tuple[int, int]] = (),
) -> bytes:
    allowed = frozenset(allowed_capabilities)
    verify_program(program, allowed)

    out = bytearray(MAGIC)
    out.append(VERSION)
    out.append(program.register_count)
    out.extend(_uleb128(len(program.instructions)))

    for instruction in program.instructions:
        out.append(instruction.opcode)
        out.append(len(instruction.operands))
        for operand in instruction.operands:
            out.extend(_uleb128(operand))

    return bytes(out)


def decode_program(
    data: bytes,
    allowed_capabilities: Iterable[tuple[int, int]] = (),
) -> Program:
    if len(data) < 7 or data[:4] != MAGIC:
        raise ValueError("bad magic")
    if data[4] != VERSION:
        raise ValueError("unsupported bytecode version")

    register_count = data[5]
    instruction_count, pos = _read_uleb128(data, 6)
    instructions = []

    for _ in range(instruction_count):
        if pos + 2 > len(data):
            raise ValueError("truncated instruction")
        opcode = data[pos]
        operand_count = data[pos + 1]
        pos += 2

        if opcode not in OP_SPECS:
            raise ValueError(f"unknown opcode 0x{opcode:02X}")

        operands = []
        for _ in range(operand_count):
            value, pos = _read_uleb128(data, pos)
            operands.append(value)
        instructions.append(Instruction(opcode, tuple(operands)))

    if pos != len(data):
        raise ValueError("trailing bytes")

    program = Program(register_count, tuple(instructions))
    verify_program(program, frozenset(allowed_capabilities))
    return program
