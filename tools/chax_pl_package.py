from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Iterable

from chax_pl_data import ConstantPool, TYPE_UTF8, decode_constant_pool, encode_constant_pool, verify_constant_pool
from chax_pl_module import Module, decode_module, encode_module, verify_module

PACKAGE_MAGIC = b"CXP1"
PACKAGE_VERSION = 1


@dataclass(frozen=True)
class Package:
    module: Module
    constants: ConstantPool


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


def verify_package(
    package: Package,
    allowed_capabilities: FrozenSet[tuple[int, int]] = frozenset(),
    *,
    allow_entry_args: bool = False,
) -> None:
    verify_module(
        package.module,
        allowed_capabilities,
        allow_entry_args=allow_entry_args,
    )
    verify_constant_pool(package.constants)
    constants_by_id = {item.constant_id: item for item in package.constants.constants}
    for function in package.module.functions:
        for pc, instruction in enumerate(function.program.instructions):
            if instruction.opcode == 0x03:
                _, constant_id = instruction.operands
                if constant_id not in constants_by_id:
                    raise ValueError(
                        f"unknown constant id {constant_id} at function {function.function_id} pc={pc}"
                    )
            elif instruction.opcode == 0x36:
                _, _, constant_id = instruction.operands
                constant = constants_by_id.get(constant_id)
                if constant is None:
                    raise ValueError(
                        f"unknown constant id {constant_id} at function {function.function_id} pc={pc}"
                    )
                if constant.type_code != TYPE_UTF8:
                    raise ValueError(
                        f"RESULT_DELTA_GET key must be UTF8 at function {function.function_id} pc={pc}"
                    )


def encode_package(
    package: Package,
    allowed_capabilities: Iterable[tuple[int, int]] = (),
    *,
    allow_entry_args: bool = False,
) -> bytes:
    allowed = frozenset(allowed_capabilities)
    verify_package(package, allowed, allow_entry_args=allow_entry_args)
    module_bytes = encode_module(
        package.module,
        allowed,
        allow_entry_args=allow_entry_args,
    )
    data_bytes = encode_constant_pool(package.constants)
    out = bytearray(PACKAGE_MAGIC)
    out.append(PACKAGE_VERSION)
    out.extend(_uleb128(len(module_bytes)))
    out.extend(module_bytes)
    out.extend(_uleb128(len(data_bytes)))
    out.extend(data_bytes)
    return bytes(out)


def decode_package(
    data: bytes,
    allowed_capabilities: Iterable[tuple[int, int]] = (),
    *,
    allow_entry_args: bool = False,
) -> Package:
    if len(data) < 7 or data[:4] != PACKAGE_MAGIC:
        raise ValueError("bad package magic")
    if data[4] != PACKAGE_VERSION:
        raise ValueError("unsupported package version")
    allowed = frozenset(allowed_capabilities)
    module_len, pos = _read_uleb128(data, 5)
    module_end = pos + module_len
    if module_end > len(data):
        raise ValueError("truncated package module")
    module = decode_module(
        data[pos:module_end],
        allowed,
        allow_entry_args=allow_entry_args,
    )
    pos = module_end
    data_len, pos = _read_uleb128(data, pos)
    data_end = pos + data_len
    if data_end > len(data):
        raise ValueError("truncated package data")
    constants = decode_constant_pool(data[pos:data_end])
    pos = data_end
    if pos != len(data):
        raise ValueError("trailing package bytes")
    package = Package(module, constants)
    verify_package(package, allowed, allow_entry_args=allow_entry_args)
    return package
