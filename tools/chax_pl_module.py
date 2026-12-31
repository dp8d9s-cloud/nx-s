from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Iterable, Tuple

from chax_pl_bytecode import Program, decode_program, encode_program, verify_program

MODULE_MAGIC = b"CXM1"
MODULE_VERSION = 1


@dataclass(frozen=True)
class Function:
    function_id: int
    arg_count: int
    program: Program


@dataclass(frozen=True)
class Module:
    entry_function_id: int
    functions: Tuple[Function, ...]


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


def verify_module(
    module: Module,
    allowed_capabilities: FrozenSet[tuple[int, int]] = frozenset(),
    *,
    allow_entry_args: bool = False,
) -> None:
    if not 0 <= module.entry_function_id <= 0xFFFF:
        raise ValueError("entry function id out of range")
    if not module.functions:
        raise ValueError("module contains no functions")

    function_map = {}
    for function in module.functions:
        if not 0 <= function.function_id <= 0xFFFF:
            raise ValueError("function id out of range")
        if function.function_id in function_map:
            raise ValueError(f"duplicate function id {function.function_id}")
        if not 0 <= function.arg_count <= 0xFF:
            raise ValueError("arg_count out of range")
        if function.arg_count > function.program.register_count:
            raise ValueError("arg_count exceeds function register count")
        verify_program(function.program, allowed_capabilities)
        function_map[function.function_id] = function

    if module.entry_function_id not in function_map:
        raise ValueError("entry function does not exist")

    entry = function_map[module.entry_function_id]
    if entry.arg_count != 0 and not allow_entry_args:
        raise ValueError("bootstrap entry function must take zero arguments")

    for function in module.functions:
        for pc, instruction in enumerate(function.program.instructions):
            if instruction.opcode != 0x22:
                continue
            _, callee_id, arg_base, argc = instruction.operands
            callee = function_map.get(callee_id)
            if callee is None:
                raise ValueError(f"unknown function id {callee_id} at function {function.function_id} pc={pc}")
            if argc != callee.arg_count:
                raise ValueError(f"call arg_count mismatch at function {function.function_id} pc={pc}")
            if arg_base + argc > function.program.register_count:
                raise ValueError(f"call argument window out of range at function {function.function_id} pc={pc}")


def encode_module(
    module: Module,
    allowed_capabilities: Iterable[tuple[int, int]] = (),
    *,
    allow_entry_args: bool = False,
) -> bytes:
    allowed = frozenset(allowed_capabilities)
    verify_module(module, allowed, allow_entry_args=allow_entry_args)

    functions = tuple(sorted(module.functions, key=lambda item: item.function_id))
    out = bytearray(MODULE_MAGIC)
    out.append(MODULE_VERSION)
    out.extend(_uleb128(module.entry_function_id))
    out.extend(_uleb128(len(functions)))

    for function in functions:
        code = encode_program(function.program, allowed)
        out.extend(_uleb128(function.function_id))
        out.append(function.arg_count)
        out.extend(_uleb128(len(code)))
        out.extend(code)

    return bytes(out)


def decode_module(
    data: bytes,
    allowed_capabilities: Iterable[tuple[int, int]] = (),
    *,
    allow_entry_args: bool = False,
) -> Module:
    if len(data) < 7 or data[:4] != MODULE_MAGIC:
        raise ValueError("bad module magic")
    if data[4] != MODULE_VERSION:
        raise ValueError("unsupported module version")

    allowed = frozenset(allowed_capabilities)
    entry_function_id, pos = _read_uleb128(data, 5)
    function_count, pos = _read_uleb128(data, pos)
    functions = []

    for _ in range(function_count):
        function_id, pos = _read_uleb128(data, pos)
        if pos >= len(data):
            raise ValueError("truncated function header")
        arg_count = data[pos]
        pos += 1
        code_length, pos = _read_uleb128(data, pos)
        end = pos + code_length
        if end > len(data):
            raise ValueError("truncated function body")
        program = decode_program(data[pos:end], allowed)
        pos = end
        functions.append(Function(function_id, arg_count, program))

    if pos != len(data):
        raise ValueError("trailing module bytes")

    module = Module(entry_function_id, tuple(functions))
    verify_module(module, allowed, allow_entry_args=allow_entry_args)
    return module
