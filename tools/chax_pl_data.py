from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Tuple

DATA_MAGIC = b"CXD1"
DATA_VERSION = 1

TYPE_U64 = 0x01
TYPE_I64 = 0x02
TYPE_BOOL = 0x03
TYPE_UTF8 = 0x04
TYPE_BYTES = 0x05


@dataclass(frozen=True)
class Constant:
    constant_id: int
    type_code: int
    value: object


@dataclass(frozen=True)
class ConstantPool:
    constants: Tuple[Constant, ...]

    def as_dict(self) -> dict[int, object]:
        return {item.constant_id: item.value for item in self.constants}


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


def _encode_payload(constant: Constant) -> bytes:
    value = constant.value
    if constant.type_code == TYPE_U64:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFFFFFFFFFF:
            raise ValueError("invalid U64 constant")
        return value.to_bytes(8, "little", signed=False)
    if constant.type_code == TYPE_I64:
        if isinstance(value, bool) or not isinstance(value, int) or not -(1 << 63) <= value < (1 << 63):
            raise ValueError("invalid I64 constant")
        return value.to_bytes(8, "little", signed=True)
    if constant.type_code == TYPE_BOOL:
        if not isinstance(value, bool):
            raise ValueError("invalid BOOL constant")
        return b"\x01" if value else b"\x00"
    if constant.type_code == TYPE_UTF8:
        if not isinstance(value, str):
            raise ValueError("invalid UTF8 constant")
        return value.encode("utf-8")
    if constant.type_code == TYPE_BYTES:
        if not isinstance(value, bytes):
            raise ValueError("invalid BYTES constant")
        return value
    raise ValueError(f"unknown constant type 0x{constant.type_code:02X}")


def _decode_payload(type_code: int, payload: bytes) -> object:
    if type_code == TYPE_U64:
        if len(payload) != 8:
            raise ValueError("invalid U64 payload length")
        return int.from_bytes(payload, "little", signed=False)
    if type_code == TYPE_I64:
        if len(payload) != 8:
            raise ValueError("invalid I64 payload length")
        return int.from_bytes(payload, "little", signed=True)
    if type_code == TYPE_BOOL:
        if payload not in (b"\x00", b"\x01"):
            raise ValueError("invalid BOOL payload")
        return payload == b"\x01"
    if type_code == TYPE_UTF8:
        try:
            return payload.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid UTF8 payload") from exc
    if type_code == TYPE_BYTES:
        return bytes(payload)
    raise ValueError(f"unknown constant type 0x{type_code:02X}")


def verify_constant_pool(pool: ConstantPool) -> None:
    seen = set()
    for constant in pool.constants:
        if not 0 <= constant.constant_id <= 0xFFFF:
            raise ValueError("constant id out of range")
        if constant.constant_id in seen:
            raise ValueError(f"duplicate constant id {constant.constant_id}")
        seen.add(constant.constant_id)
        _encode_payload(constant)


def encode_constant_pool(pool: ConstantPool) -> bytes:
    verify_constant_pool(pool)
    constants = tuple(sorted(pool.constants, key=lambda item: item.constant_id))
    out = bytearray(DATA_MAGIC)
    out.append(DATA_VERSION)
    out.extend(_uleb128(len(constants)))
    for constant in constants:
        payload = _encode_payload(constant)
        out.extend(_uleb128(constant.constant_id))
        out.append(constant.type_code)
        out.extend(_uleb128(len(payload)))
        out.extend(payload)
    return bytes(out)


def decode_constant_pool(data: bytes) -> ConstantPool:
    if len(data) < 6 or data[:4] != DATA_MAGIC:
        raise ValueError("bad data magic")
    if data[4] != DATA_VERSION:
        raise ValueError("unsupported data version")
    count, pos = _read_uleb128(data, 5)
    constants = []
    for _ in range(count):
        constant_id, pos = _read_uleb128(data, pos)
        if pos >= len(data):
            raise ValueError("truncated constant header")
        type_code = data[pos]
        pos += 1
        payload_len, pos = _read_uleb128(data, pos)
        end = pos + payload_len
        if end > len(data):
            raise ValueError("truncated constant payload")
        value = _decode_payload(type_code, data[pos:end])
        pos = end
        constants.append(Constant(constant_id, type_code, value))
    if pos != len(data):
        raise ValueError("trailing data bytes")
    pool = ConstantPool(tuple(constants))
    verify_constant_pool(pool)
    return pool
