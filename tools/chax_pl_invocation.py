from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Sequence

from chax_pl_capabilities import SAFE_TOKEN

INVOCATION_SCHEMA_VERSION = "chax.pl.invoke.v0.8"
SUPPORTED_INVOCATION_TYPES = frozenset({"u64", "token"})
MAX_INVOCATION_ARGS = 32
U64_MAX = 0xFFFFFFFFFFFFFFFF


@dataclass(frozen=True)
class InvocationArgSpec:
    name: str
    kind: str


@dataclass(frozen=True)
class InvocationSchema:
    args: tuple[InvocationArgSpec, ...]
    version: str = INVOCATION_SCHEMA_VERSION


def validate_invocation_schema(schema: InvocationSchema) -> None:
    if schema.version != INVOCATION_SCHEMA_VERSION:
        raise ValueError("unsupported invocation schema version")
    if not 0 <= len(schema.args) <= MAX_INVOCATION_ARGS:
        raise ValueError("invocation arg count out of range")

    names: set[str] = set()
    for index, spec in enumerate(schema.args):
        if not isinstance(spec.name, str) or SAFE_TOKEN.fullmatch(spec.name) is None:
            raise ValueError(f"invocation arg[{index}] name must be SAFE_TOKEN")
        if spec.name in names:
            raise ValueError(f"duplicate invocation arg name {spec.name}")
        names.add(spec.name)
        if spec.kind not in SUPPORTED_INVOCATION_TYPES:
            raise ValueError(f"unsupported invocation arg type {spec.kind}")


def canonical_invocation_schema_bytes(schema: InvocationSchema) -> bytes:
    validate_invocation_schema(schema)
    payload = {
        "version": schema.version,
        "args": [
            {"name": spec.name, "kind": spec.kind}
            for spec in schema.args
        ],
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def invocation_schema_sha256(schema: InvocationSchema) -> str:
    return sha256(canonical_invocation_schema_bytes(schema)).hexdigest()


def normalize_invocation_args(
    schema: InvocationSchema,
    args: Sequence[object],
) -> tuple[object, ...]:
    validate_invocation_schema(schema)
    if len(args) != len(schema.args):
        raise ValueError("invocation arg_count mismatch")

    normalized: list[object] = []
    for index, (spec, value) in enumerate(zip(schema.args, args)):
        if spec.kind == "u64":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"invocation arg[{index}] must be u64")
            if not 0 <= value <= U64_MAX:
                raise ValueError(f"invocation arg[{index}] u64 out of range")
            normalized.append(value)
            continue

        if not isinstance(value, str) or SAFE_TOKEN.fullmatch(value) is None:
            raise ValueError(f"invocation arg[{index}] must be SAFE_TOKEN")
        normalized.append(value)

    return tuple(normalized)
