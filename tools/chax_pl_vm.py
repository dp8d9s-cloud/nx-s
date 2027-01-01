from __future__ import annotations

import json
import math
import struct
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Protocol, Sequence

from chax_pl_bytecode import OP_SPECS, Program, decode_program, verify_program
from chax_pl_capabilities import SAFE_TOKEN, CapabilityBinding, load_capability_bindings
from chax_pl_module import Function, Module, decode_module, verify_module
from chax_pl_package import Package, decode_package, verify_package
from chax_pl_invocation import (
    InvocationSchema,
    invocation_schema_sha256,
    normalize_invocation_args,
)


class ChaXVmError(RuntimeError):
    pass


class ChaXVmTrap(ChaXVmError):
    pass


@dataclass(frozen=True)
class CapabilityResult:
    result_code: int
    value: object = None
    confidence: int = 0
    error: str | None = None
    delta: dict[str, object] | None = None
    namespace: int | None = None
    action: int | None = None

    @property
    def ok(self) -> bool:
        return self.result_code == 0


CapabilityTypeValidator = Callable[[object], bool]


class CapabilityAdapter(Protocol):
    def call(
        self,
        namespace: int,
        action: int,
        args: Sequence[object],
    ) -> CapabilityResult: ...


@dataclass(frozen=True)
class VmResult:
    return_value: object
    steps: int
    halted_pc: int
    registers: tuple[object, ...]


@dataclass(frozen=True)
class _FrameResult:
    return_value: object
    halted_pc: int
    registers: tuple[object, ...]


@dataclass
class _StepBudget:
    steps: int = 0


class ChaXText(str):
    """TEXT value (v2.2 extension): arbitrary UTF-8 text, distinct from
    TOKEN. Tokens stay SAFE_TOKEN-shaped (identifier-like, <=48 chars);
    documents, HTML and user input are TEXT and can never flow into a
    token-typed slot (TOKEN_EQ, map keys, capability args) without an
    explicit, trapping conversion."""


class ChaXBuilder:
    """TEXT builder (v2.16 extension): a mutable accumulator for TEXT,
    in the same family as the (already mutable, reference-copied) list
    and map values. Appends are amortized; the value stays a builder
    until TEXT_BUILDER_FINISH snapshots it into an immutable TEXT.
    Builders never cross a capability boundary (they are not TEXT,
    TOKEN, INT or FLOAT, so every typed consumer traps)."""

    __slots__ = ("parts", "chars")

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.chars = 0

    def add(self, chunk: str) -> None:
        self.chars += len(chunk)
        if self.chars > 1_048_576:
            raise ChaXVmTrap("text builder size limit exceeded")
        self.parts.append(chunk)

    def finish(self) -> str:
        joined = "".join(self.parts)
        if len(joined) > 32768:
            raise ChaXVmTrap("text length limit exceeded (builder finish)")
        return joined


def _require_float(value: object, *, pc: int, role: str) -> float:
    if not isinstance(value, float):
        raise ChaXVmTrap(f"{role} must be FLOAT at pc={pc} (convert with i2f)")
    return value


def _f64_text(value: float, *, pc: int) -> "ChaXText":
    """Canonical float -> text (v2.9): fixed 6 decimal places, trailing
    zeros trimmed. Display conversion; full precision lives in f64."""
    if not math.isfinite(value):
        raise ChaXVmTrap(f"fstr of non-finite value at pc={pc}")
    text = f"{value:.6f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return ChaXText(text)


def _json_to_value(node, counter: list, depth: int = 0):
    counter[0] += 1
    if counter[0] > 4096:
        raise ChaXVmTrap("JSON document too large")
    if depth > 128:
        raise ChaXVmTrap("JSON document too deep")
    if node is None:
        return 0
    if isinstance(node, bool):
        return int(node)
    if isinstance(node, int):
        if node < -(1 << 63) or node > (1 << 63) - 1:
            raise ChaXVmTrap("JSON integer out of i64 range")
        return node
    if isinstance(node, float):
        if not math.isfinite(node):
            raise ChaXVmTrap("JSON non-finite number")
        return node
    if isinstance(node, str):
        if len(node) > 32768:
            raise ChaXVmTrap("JSON string too long")
        if _has_lone_surrogate(node):
            raise ChaXVmTrap("JSON string contains a lone surrogate")
        return ChaXText(node)
    if isinstance(node, list):
        return [_json_to_value(item, counter, depth + 1) for item in node]
    if isinstance(node, dict):
        out = {}
        for key, val in node.items():
            if _has_lone_surrogate(key):
                raise ChaXVmTrap("JSON key contains a lone surrogate")
            out[ChaXText(key)] = _json_to_value(val, counter, depth + 1)
        return out
    raise ChaXVmTrap("unsupported JSON value")


def _value_to_json(value, depth: int) -> str:
    if depth > 32:
        raise ChaXVmTrap("value nested too deeply for JSON")
    if isinstance(value, bool):
        raise ChaXVmTrap("booleans have no JSON form in NX-S")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ChaXVmTrap("non-finite float has no JSON form")
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return repr(value)
    if isinstance(value, str):
        return json.dumps(str(value), ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(_value_to_json(v, depth + 1) for v in value) + "]"
    if isinstance(value, dict):
        parts = []
        for key, val in value.items():
            if not isinstance(key, str):
                raise ChaXVmTrap("JSON object keys must be TEXT")
            parts.append(json.dumps(str(key), ensure_ascii=False) + ":"
                         + _value_to_json(val, depth + 1))
        return "{" + ",".join(parts) + "}"
    raise ChaXVmTrap("value has no JSON form")


def _require_text(value: object, *, pc: int, role: str) -> str:
    if not isinstance(value, str):
        raise ChaXVmTrap(f"{role} must be TEXT or TOKEN at pc={pc}")
    return value


def _require_int(value: object, *, pc: int, role: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ChaXVmTrap(f"{role} must be integer at pc={pc}")
    return value


def _trunc_div(lhs: int, rhs: int) -> int:
    quotient = abs(lhs) // abs(rhs)
    return -quotient if (lhs < 0) ^ (rhs < 0) else quotient


def _has_lone_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _require_safe_token(value: object, *, pc: int, role: str) -> str:
    if not isinstance(value, str) or SAFE_TOKEN.fullmatch(value) is None:
        raise ChaXVmTrap(f"{role} must be SAFE_TOKEN at pc={pc}")
    return value


def _canonical_token_to_u64(value: object, *, pc: int) -> int:
    token = _require_safe_token(value, pc=pc, role="TOKEN_TO_U64 source")
    if not token.isascii() or not token.isdigit():
        raise ChaXVmTrap(f"TOKEN_TO_U64 requires canonical decimal token at pc={pc}")
    if len(token) > 1 and token[0] == "0":
        raise ChaXVmTrap(f"TOKEN_TO_U64 requires canonical decimal token at pc={pc}")
    parsed = int(token)
    if parsed > 0xFFFFFFFFFFFFFFFF:
        raise ChaXVmTrap(f"TOKEN_TO_U64 out of range at pc={pc}")
    return parsed


def _validate_capability_result(result: object) -> CapabilityResult:
    if not isinstance(result, CapabilityResult):
        raise ChaXVmTrap("capability adapter returned invalid result type")
    if isinstance(result.result_code, bool) or not isinstance(result.result_code, int):
        raise ChaXVmTrap("capability result_code must be integer")
    if not 0 <= result.result_code <= 0xFF:
        raise ChaXVmTrap("capability result_code out of range")
    if isinstance(result.confidence, bool) or not isinstance(result.confidence, int):
        raise ChaXVmTrap("capability confidence must be integer")
    if not 0 <= result.confidence <= 0xFF:
        raise ChaXVmTrap("capability confidence out of range")
    if result.delta is not None:
        if not isinstance(result.delta, dict):
            raise ChaXVmTrap("capability delta must be dict")
        if any(not isinstance(key, str) for key in result.delta):
            raise ChaXVmTrap("capability delta keys must be strings")
    return result


class ChaXReferenceVm:
    def __init__(
        self,
        *,
        capability_adapter: CapabilityAdapter | None = None,
        allowed_capabilities: Iterable[tuple[int, int]] = (),
        capability_bindings: dict[tuple[int, int], CapabilityBinding] | None = None,
        capability_type_validators: dict[str, CapabilityTypeValidator] | None = None,
        max_steps: int = 10000,
        max_call_depth: int = 64,
        max_bytecode_bytes: int = 1048576,
        max_cache_entries: int = 128,
        max_cached_blob_bytes: int = 65536,
        checkpoint_sink: Callable[[int], None] | None = None,
    ) -> None:
        if max_steps <= 0:
            raise ValueError("max_steps must be positive")
        if max_call_depth <= 0:
            raise ValueError("max_call_depth must be positive")
        if max_bytecode_bytes <= 0:
            raise ValueError("max_bytecode_bytes must be positive")
        if max_cache_entries < 0:
            raise ValueError("max_cache_entries must not be negative")
        if max_cached_blob_bytes < 0:
            raise ValueError("max_cached_blob_bytes must not be negative")
        self.capability_adapter = capability_adapter
        self.capability_type_validators = dict(capability_type_validators or {})
        explicit_allowed = frozenset(allowed_capabilities)
        self.capability_bindings = dict(capability_bindings or {})
        if self.capability_bindings:
            binding_allowed = frozenset(self.capability_bindings.keys())
            if explicit_allowed and explicit_allowed != binding_allowed:
                raise ValueError("allowed_capabilities do not match capability_bindings")
            self.allowed_capabilities = binding_allowed
        else:
            self.allowed_capabilities = explicit_allowed
        self.max_steps = max_steps
        self._handlers: list = []
        self.max_call_depth = max_call_depth
        self.max_bytecode_bytes = max_bytecode_bytes
        self.max_cache_entries = max_cache_entries
        self.max_cached_blob_bytes = max_cached_blob_bytes
        self.checkpoint_sink = checkpoint_sink
        self._program_cache: OrderedDict[bytes, Program] = OrderedDict()
        self._module_cache: OrderedDict[bytes, Module] = OrderedDict()
        self._package_cache: OrderedDict[object, Package] = OrderedDict()
        self._program_cache_hits = 0
        self._program_cache_misses = 0
        self._module_cache_hits = 0
        self._module_cache_misses = 0
        self._package_cache_hits = 0
        self._package_cache_misses = 0

    @classmethod
    def from_registry(
        cls,
        registry_path: str | Path,
        *,
        capability_adapter: CapabilityAdapter | None = None,
        capability_type_validators: dict[str, CapabilityTypeValidator] | None = None,
        max_steps: int = 10000,
        max_call_depth: int = 64,
        max_bytecode_bytes: int = 1048576,
        max_cache_entries: int = 128,
        max_cached_blob_bytes: int = 65536,
        checkpoint_sink: Callable[[int], None] | None = None,
    ) -> "ChaXReferenceVm":
        bindings = load_capability_bindings(registry_path)
        return cls(
            capability_adapter=capability_adapter,
            capability_bindings=bindings,
            capability_type_validators=capability_type_validators,
            max_steps=max_steps,
            max_call_depth=max_call_depth,
            max_bytecode_bytes=max_bytecode_bytes,
            max_cache_entries=max_cache_entries,
            max_cached_blob_bytes=max_cached_blob_bytes,
            checkpoint_sink=checkpoint_sink,
        )

    def cache_stats(self) -> dict[str, int]:
        return {
            "program_hits": self._program_cache_hits,
            "program_misses": self._program_cache_misses,
            "module_hits": self._module_cache_hits,
            "module_misses": self._module_cache_misses,
            "program_entries": len(self._program_cache),
            "module_entries": len(self._module_cache),
            "package_hits": self._package_cache_hits,
            "package_misses": self._package_cache_misses,
            "package_entries": len(self._package_cache),
        }

    def _check_blob_size(self, data: bytes) -> None:
        if len(data) > self.max_bytecode_bytes:
            raise ChaXVmTrap("bytecode size limit exceeded")

    def _cache_get(self, cache, data: bytes):
        value = cache.pop(data, None)
        if value is not None:
            cache[data] = value
        return value

    def _cache_put(
        self,
        cache,
        key: object,
        value: object,
        *,
        blob_size: int | None = None,
    ) -> None:
        size = len(key) if blob_size is None and isinstance(key, (bytes, bytearray)) else blob_size
        if size is None:
            raise ValueError("cache blob_size required for non-byte key")
        if self.max_cache_entries == 0 or size > self.max_cached_blob_bytes:
            return
        cache.pop(key, None)
        cache[key] = value
        while len(cache) > self.max_cache_entries:
            cache.popitem(last=False)

    def execute_bytes(self, data: bytes) -> VmResult:
        self._check_blob_size(data)
        program = self._cache_get(self._program_cache, data)
        if program is None:
            self._program_cache_misses += 1
            program = decode_program(data, self.allowed_capabilities)
            self._cache_put(self._program_cache, data, program)
        else:
            self._program_cache_hits += 1
        return self._execute_verified_program(program)

    def execute(self, program: Program) -> VmResult:
        verify_program(program, self.allowed_capabilities)
        return self._execute_verified_program(program)

    def _execute_verified_program(self, program: Program) -> VmResult:
        budget = _StepBudget()
        frame = self._run_function(
            program=program,
            initial_args=(),
            function_map=None,
            depth=1,
            budget=budget,
            constants=None,
        )
        return VmResult(frame.return_value, budget.steps, frame.halted_pc, frame.registers)

    def execute_module_bytes(self, data: bytes) -> VmResult:
        self._check_blob_size(data)
        module = self._cache_get(self._module_cache, data)
        if module is None:
            self._module_cache_misses += 1
            module = decode_module(data, self.allowed_capabilities)
            self._cache_put(self._module_cache, data, module)
        else:
            self._module_cache_hits += 1
        return self._execute_verified_module(module)

    def execute_module(self, module: Module) -> VmResult:
        verify_module(module, self.allowed_capabilities)
        return self._execute_verified_module(module)

    def _execute_verified_module(self, module: Module) -> VmResult:
        function_map = {function.function_id: function for function in module.functions}
        entry = function_map[module.entry_function_id]
        budget = _StepBudget()
        frame = self._run_function(
            program=entry.program,
            initial_args=(),
            function_map=function_map,
            depth=1,
            budget=budget,
            constants=None,
        )
        return VmResult(frame.return_value, budget.steps, frame.halted_pc, frame.registers)

    def execute_package_bytes(self, data: bytes) -> VmResult:
        self._check_blob_size(data)
        package = self._cache_get(self._package_cache, data)
        if package is None:
            self._package_cache_misses += 1
            package = decode_package(data, self.allowed_capabilities)
            self._cache_put(self._package_cache, data, package)
        else:
            self._package_cache_hits += 1
        return self._execute_verified_package(package)

    def execute_package(self, package: Package) -> VmResult:
        verify_package(package, self.allowed_capabilities)
        return self._execute_verified_package(package)

    def invoke_package_bytes(
        self,
        data: bytes,
        *,
        schema: InvocationSchema,
        args: Sequence[object],
    ) -> VmResult:
        self._check_blob_size(data)
        try:
            normalized_args = normalize_invocation_args(schema, args)
        except ValueError as error:
            raise ChaXVmTrap(str(error)) from error

        schema_id = invocation_schema_sha256(schema)
        cache_key = ("invoke-v0.8", schema_id, bytes(data))
        package = self._cache_get(self._package_cache, cache_key)
        if package is None:
            self._package_cache_misses += 1
            package = decode_package(
                data,
                self.allowed_capabilities,
                allow_entry_args=True,
            )
            self._cache_put(
                self._package_cache,
                cache_key,
                package,
                blob_size=len(data),
            )
        else:
            self._package_cache_hits += 1

        return self._execute_verified_package(
            package,
            initial_args=normalized_args,
        )

    def invoke_package(
        self,
        package: Package,
        *,
        schema: InvocationSchema,
        args: Sequence[object],
    ) -> VmResult:
        try:
            normalized_args = normalize_invocation_args(schema, args)
        except ValueError as error:
            raise ChaXVmTrap(str(error)) from error
        verify_package(
            package,
            self.allowed_capabilities,
            allow_entry_args=True,
        )
        return self._execute_verified_package(
            package,
            initial_args=normalized_args,
        )

    def _execute_verified_package(
        self,
        package: Package,
        *,
        initial_args: Sequence[object] = (),
    ) -> VmResult:
        function_map = {function.function_id: function for function in package.module.functions}
        entry = function_map[package.module.entry_function_id]
        if len(initial_args) != entry.arg_count:
            raise ChaXVmTrap("entry arg_count mismatch")
        constants = package.constants.as_dict()
        budget = _StepBudget()
        frame = self._run_function(
            program=entry.program,
            initial_args=initial_args,
            function_map=function_map,
            depth=1,
            budget=budget,
            constants=constants,
        )
        return VmResult(frame.return_value, budget.steps, frame.halted_pc, frame.registers)

    def _tick(self, budget: _StepBudget) -> None:
        if budget.steps >= self.max_steps:
            raise ChaXVmTrap("step limit exceeded")
        budget.steps += 1

    def _run_function(
        self,
        *,
        program: Program,
        initial_args: Sequence[object],
        function_map: dict[int, Function] | None,
        depth: int,
        budget: _StepBudget,
        constants: dict[int, object] | None,
    ) -> _FrameResult:
        if depth > self.max_call_depth:
            raise ChaXVmTrap("call depth limit exceeded")
        if len(initial_args) > program.register_count:
            raise ChaXVmTrap("function argument window exceeds register file")

        if depth == 0:
            self._handlers = []
        registers: list[object] = [0] * program.register_count
        for index, value in enumerate(initial_args):
            registers[index] = value
        pc = 0
        cur_opcode: int | None = None

        while True:
            try:
                while True:
                    self._tick(budget)
                    if pc < 0 or pc >= len(program.instructions):
                        raise ChaXVmTrap(f"pc out of range: {pc}")

                    instruction = program.instructions[pc]
                    next_pc = pc + 1
                    opcode = instruction.opcode
                    cur_opcode = opcode
                    op = instruction.operands

                    if opcode == 0x00:
                        pass

                    elif opcode == 0x01:
                        dst, value = op
                        if value > 0xFFFFFFFFFFFFFFFF:
                            raise ChaXVmTrap(f"U64 constant out of range at pc={pc}")
                        registers[dst] = value

                    elif opcode == 0x02:
                        dst, src = op
                        registers[dst] = registers[src]

                    elif opcode == 0x03:
                        dst, constant_id = op
                        if constants is None:
                            raise ChaXVmTrap("LOAD_CONST requires a CXP1 package")
                        if constant_id not in constants:
                            raise ChaXVmTrap(f"unknown constant id {constant_id}")
                        registers[dst] = constants[constant_id]

                    elif opcode in (0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x18,
                                    0x19, 0x1A, 0x1C, 0x1D, 0x1E, 0x1F, 0x59):
                        dst, lhs_reg, rhs_reg = op
                        lhs = _require_int(registers[lhs_reg], pc=pc, role="lhs")
                        rhs = _require_int(registers[rhs_reg], pc=pc, role="rhs")
                        if opcode == 0x10:
                            registers[dst] = lhs + rhs
                        elif opcode == 0x11:
                            registers[dst] = lhs - rhs
                        elif opcode == 0x12:
                            registers[dst] = lhs * rhs
                        elif opcode == 0x13:
                            if rhs == 0:
                                raise ChaXVmTrap(f"division by zero at pc={pc}")
                            registers[dst] = _trunc_div(lhs, rhs)
                        elif opcode == 0x14:
                            registers[dst] = int(lhs == rhs)
                        elif opcode == 0x18:
                            if rhs == 0:
                                raise ChaXVmTrap(f"modulo by zero at pc={pc}")
                            registers[dst] = lhs - _trunc_div(lhs, rhs) * rhs
                        elif opcode == 0x19:  # I64_NE (v2.8)
                            registers[dst] = int(lhs != rhs)
                        elif opcode == 0x1A:  # I64_LE (v2.8)
                            registers[dst] = int(lhs <= rhs)
                        elif opcode == 0x1C:  # I64_AND (v2.8)
                            registers[dst] = lhs & rhs
                        elif opcode == 0x1D:  # I64_OR (v2.8)
                            registers[dst] = lhs | rhs
                        elif opcode == 0x1E:  # I64_XOR (v2.8)
                            registers[dst] = lhs ^ rhs
                        elif opcode in (0x1F, 0x59):  # SHL / SHR (v2.8)
                            if rhs < 0 or rhs > 63:
                                raise ChaXVmTrap(f"shift count out of range at pc={pc}")
                            if opcode == 0x1F:
                                v = (lhs << rhs) & 0xFFFFFFFFFFFFFFFF
                                registers[dst] = v - (1 << 64) if v >= (1 << 63) else v
                            else:
                                registers[dst] = lhs >> rhs
                        else:
                            registers[dst] = int(lhs < rhs)

                    elif opcode == 0x1B:  # I64_NOT (v2.8 extension)
                        dst, src_reg = op
                        value = _require_int(registers[src_reg], pc=pc, role="not operand")
                        registers[dst] = int(value == 0)

                    elif opcode == 0x5C:  # F64_CONST (v2.9 extension)
                        dst, bits = op
                        registers[dst] = struct.unpack(
                            "<d", struct.pack("<Q", bits))[0]

                    elif opcode in (0x5D, 0x5E, 0x5F, 0x60, 0x61, 0x62):
                        dst, lhs_reg, rhs_reg = op
                        lhs = _require_float(registers[lhs_reg], pc=pc, role="float lhs")
                        rhs = _require_float(registers[rhs_reg], pc=pc, role="float rhs")
                        if opcode == 0x5D:
                            registers[dst] = lhs + rhs
                        elif opcode == 0x5E:
                            registers[dst] = lhs - rhs
                        elif opcode == 0x5F:
                            registers[dst] = lhs * rhs
                        elif opcode == 0x60:
                            if rhs == 0.0:
                                raise ChaXVmTrap(f"float division by zero at pc={pc}")
                            registers[dst] = lhs / rhs
                        elif opcode == 0x61:
                            registers[dst] = int(lhs < rhs)
                        else:
                            registers[dst] = int(lhs == rhs)

                    elif opcode == 0x63:  # I64_TO_F64 (v2.9)
                        dst, src_reg = op
                        value = _require_int(registers[src_reg], pc=pc, role="i2f operand")
                        registers[dst] = float(value)

                    elif opcode == 0x64:  # F64_TO_I64 (v2.9)
                        dst, src_reg = op
                        value = _require_float(registers[src_reg], pc=pc, role="f2i operand")
                        if not math.isfinite(value) or abs(value) >= 9223372036854775808.0:
                            raise ChaXVmTrap(f"f2i out of range at pc={pc}")
                        registers[dst] = int(value)

                    elif opcode == 0x65:  # F64_SQRT (v2.9)
                        dst, src_reg = op
                        value = _require_float(registers[src_reg], pc=pc, role="fsqrt operand")
                        if value < 0:
                            raise ChaXVmTrap(f"fsqrt of negative at pc={pc}")
                        registers[dst] = math.sqrt(value)

                    elif opcode == 0x66:  # F64_TO_TEXT (v2.9)
                        dst, src_reg = op
                        value = _require_float(registers[src_reg], pc=pc, role="fstr operand")
                        registers[dst] = _f64_text(value, pc=pc)

                    elif opcode == 0x67:  # JSON_PARSE (v2.10 extension)
                        dst, src_reg = op
                        raw = _require_text(registers[src_reg], pc=pc, role="jparse input")
                        try:
                            node = json.loads(
                                raw,
                                parse_constant=lambda s: (_ for _ in ()).throw(
                                    ValueError(s)))
                        except (ValueError, RecursionError):
                            raise ChaXVmTrap(f"invalid JSON at pc={pc}")
                        registers[dst] = _json_to_value(node, [0])

                    elif opcode == 0x68:  # JSON_STRINGIFY (v2.10 extension)
                        dst, src_reg = op
                        text = _value_to_json(registers[src_reg], 0)
                        if len(text) > 32768:
                            raise ChaXVmTrap(f"JSON output too long at pc={pc}")
                        registers[dst] = ChaXText(text)

                    elif opcode == 0x16:
                        dst, lhs_reg, rhs_reg = op
                        lhs = _require_safe_token(registers[lhs_reg], pc=pc, role="TOKEN_EQ lhs")
                        rhs = _require_safe_token(registers[rhs_reg], pc=pc, role="TOKEN_EQ rhs")
                        registers[dst] = int(lhs == rhs)

                    elif opcode == 0x17:
                        dst, src_reg = op
                        registers[dst] = _canonical_token_to_u64(registers[src_reg], pc=pc)

                    elif opcode == 0x20:
                        (target,) = op
                        next_pc = target

                    elif opcode == 0x21:
                        cond_reg, target = op
                        cond = _require_int(registers[cond_reg], pc=pc, role="condition")
                        if cond != 0:
                            next_pc = target

                    elif opcode == 0x22:
                        dst, function_id, arg_base, argc = op
                        if function_map is None:
                            raise ChaXVmTrap("CALL requires a CXM1 module")
                        callee = function_map.get(function_id)
                        if callee is None:
                            raise ChaXVmTrap(f"unknown function id {function_id}")
                        if argc != callee.arg_count:
                            raise ChaXVmTrap("call arg_count mismatch")
                        args = tuple(registers[arg_base : arg_base + argc])
                        if len(args) != argc:
                            raise ChaXVmTrap("call argument window out of range")
                        child = self._run_function(
                            program=callee.program,
                            initial_args=args,
                            function_map=function_map,
                            depth=depth + 1,
                            budget=budget,
                            constants=constants,
                        )
                        registers[dst] = child.return_value

                    elif opcode == 0x23:
                        (src,) = op
                        return _FrameResult(registers[src], pc, tuple(registers))

                    elif opcode == 0x30:
                        dst, namespace, action, arg_base, argc = op
                        pair = (namespace, action)
                        if pair not in self.allowed_capabilities:
                            raise ChaXVmTrap("capability not authorized")
                        binding = self.capability_bindings.get(pair)
                        if self.capability_bindings and binding is None:
                            raise ChaXVmTrap("capability contract missing")
                        if binding is not None:
                            if binding.effect != "read":
                                raise ChaXVmTrap(
                                    "non-read capability forbidden in bootstrap runtime"
                                )
                            try:
                                binding.validate_arity(argc)
                            except ValueError as exc:
                                raise ChaXVmTrap(str(exc)) from exc
                        if self.capability_adapter is None:
                            raise ChaXVmTrap("no capability adapter installed")
                        args = tuple(registers[arg_base : arg_base + argc])
                        if binding is not None:
                            for spec, value in zip(binding.args, args):
                                validator = self.capability_type_validators.get(spec.type_name)
                                if validator is None:
                                    raise ChaXVmTrap(
                                        f"no runtime validator for capability arg type {spec.type_name}"
                                    )
                                try:
                                    valid = bool(validator(value))
                                except Exception as exc:
                                    raise ChaXVmTrap(
                                        f"capability arg validator failed for type {spec.type_name}"
                                    ) from exc
                                if not valid:
                                    raise ChaXVmTrap(
                                        f"capability arg {spec.name} failed type {spec.type_name}"
                                    )
                        result = _validate_capability_result(
                            self.capability_adapter.call(namespace, action, args)
                        )
                        if result.namespace != namespace or result.action != action:
                            raise ChaXVmTrap("capability adapter result identity mismatch")
                        registers[dst] = result

                    elif opcode == 0x31:
                        (result_reg,) = op
                        result = registers[result_reg]
                        if not isinstance(result, CapabilityResult):
                            raise ChaXVmTrap(f"VERIFY requires CapabilityResult at pc={pc}")
                        if result.namespace is None or result.action is None:
                            raise ChaXVmTrap("capability result identity missing")
                        binding = self.capability_bindings.get((result.namespace, result.action))
                        if binding is None:
                            raise ChaXVmTrap("capability result contract not registered")
                        try:
                            binding.validate_result(
                                result_code=result.result_code,
                                confidence=result.confidence,
                                delta=result.delta,
                            )
                        except ValueError as exc:
                            raise ChaXVmTrap(str(exc)) from exc

                    elif opcode == 0x32:
                        (checkpoint_id,) = op
                        if self.checkpoint_sink is not None:
                            self.checkpoint_sink(checkpoint_id)

                    elif opcode == 0x33:
                        (trap_code,) = op
                        raise ChaXVmTrap(f"explicit trap {trap_code}")

                    elif opcode == 0x34:
                        dst, result_reg = op
                        result = registers[result_reg]
                        if not isinstance(result, CapabilityResult):
                            raise ChaXVmTrap(f"RESULT_CODE requires CapabilityResult at pc={pc}")
                        registers[dst] = result.result_code

                    elif opcode == 0x35:
                        dst, result_reg = op
                        result = registers[result_reg]
                        if not isinstance(result, CapabilityResult):
                            raise ChaXVmTrap(f"RESULT_CONFIDENCE requires CapabilityResult at pc={pc}")
                        registers[dst] = result.confidence

                    elif opcode == 0x36:
                        dst, result_reg, constant_id = op
                        if constants is None:
                            raise ChaXVmTrap("RESULT_DELTA_GET requires a CXP1 package")
                        key = constants.get(constant_id)
                        if not isinstance(key, str):
                            raise ChaXVmTrap("RESULT_DELTA_GET key must be UTF8/string")
                        result = registers[result_reg]
                        if not isinstance(result, CapabilityResult):
                            raise ChaXVmTrap(f"RESULT_DELTA_GET requires CapabilityResult at pc={pc}")
                        delta = result.delta or {}
                        if key not in delta:
                            raise ChaXVmTrap(f"capability delta key missing: {key}")
                        registers[dst] = delta[key]

                    elif opcode == 0x40:  # LIST_NEW (v2.1 extension)
                        (dst,) = op
                        registers[dst] = []

                    elif opcode == 0x41:  # LIST_PUSH (v2.1 extension)
                        list_reg, value_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_PUSH requires a list at pc={pc}")
                        if len(target) >= 4096:
                            raise ChaXVmTrap(f"list size limit exceeded at pc={pc}")
                        target.append(registers[value_reg])

                    elif opcode == 0x71:  # LIST_SET (v2.18 extension)
                        list_reg, index_reg, value_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_SET requires a list at pc={pc}")
                        index = _require_int(registers[index_reg], pc=pc, role="list index")
                        if index < 0 or index >= len(target):
                            raise ChaXVmTrap(f"list index out of range at pc={pc}")
                        target[index] = registers[value_reg]

                    elif opcode == 0x42:  # LIST_GET (v2.1 extension)
                        dst, list_reg, index_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_GET requires a list at pc={pc}")
                        index = _require_int(registers[index_reg], pc=pc, role="list index")
                        if index < 0 or index >= len(target):
                            raise ChaXVmTrap(f"list index out of range at pc={pc}")
                        registers[dst] = target[index]

                    elif opcode == 0x43:  # LIST_LEN (v2.1 extension)
                        dst, list_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_LEN requires a list at pc={pc}")
                        registers[dst] = len(target)

                    elif opcode == 0x44:  # MAP_NEW (v2.1 extension)
                        (dst,) = op
                        registers[dst] = {}

                    elif opcode == 0x45:  # MAP_SET (v2.1 extension)
                        map_reg, key_reg, value_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_SET requires a map at pc={pc}")
                        key = registers[key_reg]
                        if not isinstance(key, int) and not isinstance(key, str):
                            raise ChaXVmTrap(f"map key must be int or token at pc={pc}")
                        if isinstance(key, str):
                            _require_safe_token(key, pc=pc, role="map key")
                        if len(target) >= 4096 and key not in target:
                            raise ChaXVmTrap(f"map size limit exceeded at pc={pc}")
                        target[key] = registers[value_reg]

                    elif opcode == 0x46:  # MAP_GET (v2.1 extension)
                        dst, map_reg, key_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_GET requires a map at pc={pc}")
                        key = registers[key_reg]
                        if key not in target:
                            raise ChaXVmTrap(f"map key missing at pc={pc}")
                        registers[dst] = target[key]

                    elif opcode == 0x47:  # MAP_HAS (v2.1 extension)
                        dst, map_reg, key_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_HAS requires a map at pc={pc}")
                        registers[dst] = int(registers[key_reg] in target)

                    elif opcode == 0x5A:  # MAP_LEN (v2.8 extension)
                        dst, map_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_LEN requires a map at pc={pc}")
                        registers[dst] = len(target)

                    elif opcode == 0x5B:  # MAP_DEL (v2.8 extension)
                        map_reg, key_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_DEL requires a map at pc={pc}")
                        key = registers[key_reg]
                        if key not in target:
                            raise ChaXVmTrap(f"MAP_DEL missing key at pc={pc}")
                        del target[key]

                    elif opcode == 0x72:  # MAP_VALUES (v2.20 extension)
                        dst, map_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_VALUES requires a map at pc={pc}")
                        registers[dst] = list(target.values())

                    elif opcode == 0x73:  # MAP_KEYS (v2.20 extension)
                        dst, map_reg = op
                        target = registers[map_reg]
                        if not isinstance(target, dict):
                            raise ChaXVmTrap(f"MAP_KEYS requires a map at pc={pc}")
                        registers[dst] = list(target.keys())

                    elif opcode == 0x74:  # FOLD (v2.21 extension)
                        dst, list_reg, init_reg, fid_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"FOLD requires a list at pc={pc}")
                        if function_map is None:
                            raise ChaXVmTrap(
                                "FOLD requires a multi-function module or package")
                        fid = _require_int(registers[fid_reg], pc=pc,
                                           role="fold fid")
                        callee = function_map.get(fid)
                        if callee is None:
                            raise ChaXVmTrap(f"unknown function id {fid}")
                        if callee.arg_count != 2:
                            raise ChaXVmTrap(
                                "fold function must take exactly 2 arguments")
                        acc = registers[init_reg]
                        # Snapshot: the traversal sees the list as it
                        # was at entry, even if the callee mutates an
                        # alias of it. Each element call runs at
                        # depth+1 on the shared step budget, exactly
                        # like CALL_IND, so the existing depth and
                        # step limits bound the whole fold.
                        for element in list(target):
                            child = self._run_function(
                                program=callee.program,
                                initial_args=(acc, element),
                                function_map=function_map,
                                depth=depth + 1,
                                budget=budget,
                                constants=constants,
                            )
                            acc = child.return_value
                        registers[dst] = acc

                    elif opcode == 0x75:  # LIST_SUM (v2.21 extension)
                        dst, list_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_SUM requires a list at pc={pc}")
                        total = 0
                        for element in target:
                            if not isinstance(element, int) \
                                    or isinstance(element, bool):
                                raise ChaXVmTrap(
                                    f"LIST_SUM requires an int list at pc={pc}")
                            total += element
                        registers[dst] = total

                    elif opcode == 0x54:  # LIST_SORT (v2.7 extension)
                        dst, list_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_SORT requires a list at pc={pc}")
                        if any(not isinstance(v, int) or isinstance(v, bool)
                               for v in target):
                            raise ChaXVmTrap(
                                f"LIST_SORT requires an int list at pc={pc}")
                        registers[dst] = sorted(target)

                    elif opcode == 0x55:  # TEXT_SPLIT (v2.7 extension)
                        dst, src_reg, sep_reg = op
                        raw = _require_text(registers[src_reg], pc=pc,
                                            role="split source")
                        sep = _require_text(registers[sep_reg], pc=pc,
                                            role="split separator")
                        if sep == "":
                            raise ChaXVmTrap(f"TEXT_SPLIT empty separator at pc={pc}")
                        parts = raw.split(sep)
                        if len(parts) > 4096:
                            raise ChaXVmTrap(f"TEXT_SPLIT part limit at pc={pc}")
                        registers[dst] = [ChaXText(p) for p in parts]

                    elif opcode == 0x6D:  # TEXT_REGEX_FIND (v2.14 extension)
                        dst, src_reg, pat_reg = op
                        raw = _require_text(registers[src_reg], pc=pc, role="rxf text")
                        pat = _require_text(registers[pat_reg], pc=pc, role="rxf pattern")
                        try:
                            from nxregex import search as _rx_search
                            registers[dst] = _rx_search(str(pat), str(raw))
                        except Exception:
                            raise ChaXVmTrap(f"bad regex at pc={pc}")

                    elif opcode == 0x6E:  # TEXT_BUILDER_NEW (v2.16 extension)
                        (dst,) = op
                        registers[dst] = ChaXBuilder()

                    elif opcode == 0x6F:  # TEXT_BUILDER_ADD (v2.16 extension)
                        builder_reg, text_reg = op
                        builder = registers[builder_reg]
                        if not isinstance(builder, ChaXBuilder):
                            raise ChaXVmTrap(
                                f"TEXT_BUILDER_ADD requires a builder at pc={pc}")
                        chunk = _require_text(registers[text_reg], pc=pc,
                                              role="builder chunk")
                        builder.add(str(chunk))

                    elif opcode == 0x70:  # TEXT_BUILDER_FINISH (v2.16 extension)
                        dst, builder_reg = op
                        builder = registers[builder_reg]
                        if not isinstance(builder, ChaXBuilder):
                            raise ChaXVmTrap(
                                f"TEXT_BUILDER_FINISH requires a builder at pc={pc}")
                        registers[dst] = ChaXText(builder.finish())

                    elif opcode == 0x69:  # TEXT_SORT (v2.11 extension)
                        dst, list_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"TEXT_SORT requires a list at pc={pc}")
                        for element in target:
                            if not isinstance(element, str):
                                raise ChaXVmTrap(
                                    f"TEXT_SORT requires TEXT elements at pc={pc}")
                        registers[dst] = sorted(target)

                    elif opcode == 0x56:  # TEXT_FIND (v2.8 extension)
                        dst, src_reg, needle_reg = op
                        raw = _require_text(registers[src_reg], pc=pc,
                                            role="find source")
                        needle = _require_text(registers[needle_reg], pc=pc,
                                               role="find needle")
                        registers[dst] = raw.find(needle)

                    elif opcode == 0x57:  # LIST_POP (v2.8 extension)
                        dst, list_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_POP requires a list at pc={pc}")
                        if not target:
                            raise ChaXVmTrap(f"LIST_POP on empty list at pc={pc}")
                        registers[dst] = target.pop()

                    elif opcode == 0x58:  # LIST_REV (v2.8 extension)
                        dst, list_reg = op
                        target = registers[list_reg]
                        if not isinstance(target, list):
                            raise ChaXVmTrap(f"LIST_REV requires a list at pc={pc}")
                        registers[dst] = target[::-1]

                    elif opcode == 0x48:  # TEXT_CONCAT (v2.2 extension)
                        dst, lhs_reg, rhs_reg = op
                        lhs = _require_text(registers[lhs_reg], pc=pc, role="concat lhs")
                        rhs = _require_text(registers[rhs_reg], pc=pc, role="concat rhs")
                        joined = lhs + rhs
                        if len(joined) > 32768:
                            raise ChaXVmTrap(f"text length limit exceeded at pc={pc}")
                        registers[dst] = ChaXText(joined)

                    elif opcode == 0x49:  # TEXT_JOIN (v2.2 extension)
                        dst, list_reg, sep_reg = op
                        items = registers[list_reg]
                        if not isinstance(items, list):
                            raise ChaXVmTrap(f"TEXT_JOIN requires a list at pc={pc}")
                        sep = _require_text(registers[sep_reg], pc=pc, role="join separator")
                        parts: list[str] = []
                        for item in items:
                            if isinstance(item, str):
                                parts.append(item)
                            elif isinstance(item, int):
                                parts.append(str(item))
                            else:
                                raise ChaXVmTrap(f"TEXT_JOIN element must be text, token or int at pc={pc}")
                        joined = sep.join(parts)
                        if len(joined) > 32768:
                            raise ChaXVmTrap(f"text length limit exceeded at pc={pc}")
                        registers[dst] = ChaXText(joined)

                    elif opcode == 0x4A:  # U64_TO_TOKEN (v2.2 extension)
                        dst, src_reg = op
                        registers[dst] = str(_require_int(registers[src_reg], pc=pc, role="int to token"))

                    elif opcode == 0x4B:  # TEXT_ESCAPE_HTML (v2.2 extension)
                        import html as _html

                        dst, src_reg = op
                        raw = _require_text(registers[src_reg], pc=pc, role="escape source")
                        registers[dst] = ChaXText(_html.escape(raw, quote=True))

                    elif opcode == 0x4C:  # RESULT_VALUE (v2.2 extension)
                        dst, result_reg = op
                        result = registers[result_reg]
                        if not isinstance(result, CapabilityResult):
                            raise ChaXVmTrap(f"RESULT_VALUE requires CapabilityResult at pc={pc}")
                        registers[dst] = result.value

                    elif opcode == 0x4D:  # LOAD_TEXT (v2.2 extension)
                        dst, constant_id = op
                        if constants is None:
                            raise ChaXVmTrap("LOAD_TEXT requires a CXP1 package")
                        if constant_id not in constants:
                            raise ChaXVmTrap(f"unknown constant id {constant_id}")
                        value = constants[constant_id]
                        if not isinstance(value, str):
                            raise ChaXVmTrap(f"LOAD_TEXT constant {constant_id} is not text")
                        registers[dst] = ChaXText(value)

                    elif opcode == 0x4E:  # TEXT_EQ (v2.2 extension)
                        dst, lhs_reg, rhs_reg = op
                        lhs = _require_text(registers[lhs_reg], pc=pc, role="text-eq lhs")
                        rhs = _require_text(registers[rhs_reg], pc=pc, role="text-eq rhs")
                        registers[dst] = int(str(lhs) == str(rhs))

                    elif opcode == 0x4F:  # TOKEN_TO_TEXT (v2.3 extension)
                        dst, src_reg = op
                        value = registers[src_reg]
                        if not isinstance(value, str) or isinstance(value, ChaXText):
                            raise ChaXVmTrap(
                                f"TOKEN_TO_TEXT requires a token at pc={pc}")
                        registers[dst] = ChaXText(value)

                    elif opcode == 0x51:  # TEXT_LEN (v2.6 extension)
                        dst, src_reg = op
                        raw = _require_text(registers[src_reg], pc=pc, role="len source")
                        registers[dst] = len(raw)

                    elif opcode == 0x52:  # TEXT_CHAR (v2.6 extension)
                        dst, src_reg, idx_reg = op
                        raw = _require_text(registers[src_reg], pc=pc, role="char source")
                        idx = _require_int(registers[idx_reg], pc=pc, role="char index")
                        if idx < 0 or idx >= len(raw):
                            raise ChaXVmTrap(f"TEXT_CHAR index out of range at pc={pc}")
                        registers[dst] = ord(raw[idx])

                    elif opcode == 0x53:  # TEXT_SLICE (v2.6 extension)
                        dst, src_reg, lo_reg, hi_reg = op
                        raw = _require_text(registers[src_reg], pc=pc, role="slice source")
                        lo = _require_int(registers[lo_reg], pc=pc, role="slice lo")
                        hi = _require_int(registers[hi_reg], pc=pc, role="slice hi")
                        if lo < 0 or hi < lo or hi > len(raw):
                            raise ChaXVmTrap(f"TEXT_SLICE range out of bounds at pc={pc}")
                        registers[dst] = ChaXText(raw[lo:hi])

                    elif opcode == 0x50:  # TEXT_TO_U64 (v2.4 extension)
                        dst, src_reg = op
                        raw = _require_text(registers[src_reg], pc=pc,
                                            role="parse source")
                        if not raw.isdigit() or not raw.isascii() \
                                or len(raw) > 19:
                            raise ChaXVmTrap(
                                f"TEXT_TO_U64 requires 1-19 ASCII digits at pc={pc}")
                        value = int(raw)
                        if value > 0x7FFFFFFFFFFFFFFF:
                            raise ChaXVmTrap(
                                f"TEXT_TO_U64 value exceeds i64 max at pc={pc}")
                        registers[dst] = value



                    elif opcode == 0x6A:  # TRY (v2.12 extension)
                        slot, target = op
                        self._handlers.append((target, slot, depth))

                    elif opcode == 0x6B:  # TRY_END (v2.12 extension)
                        if not self._handlers or self._handlers[-1][2] != depth:
                            raise ChaXVmTrap(f"endtry without try at pc={pc}")
                        self._handlers.pop()

                    elif opcode == 0x6C:  # CALL_IND (v2.13 extension)
                        dst, fid_reg, arg_base, argc = op
                        if function_map is None:
                            raise ChaXVmTrap("CALL_IND requires a CXM1 module")
                        fid = _require_int(registers[fid_reg], pc=pc, role="callv fid")
                        callee = function_map.get(fid)
                        if callee is None:
                            raise ChaXVmTrap(f"unknown function id {fid}")
                        if argc != callee.arg_count:
                            raise ChaXVmTrap("call arg_count mismatch")
                        args = tuple(registers[arg_base : arg_base + argc])
                        if len(args) != argc:
                            raise ChaXVmTrap("call argument window out of range")
                        child = self._run_function(
                            program=callee.program,
                            initial_args=args,
                            function_map=function_map,
                            depth=depth + 1,
                            budget=budget,
                            constants=constants,
                        )
                        registers[dst] = child.return_value

                    else:
                        raise ChaXVmTrap(f"unsupported opcode 0x{opcode:02X}")


                    

                    pc = next_pc

            except ChaXVmTrap as trap:
                while self._handlers and self._handlers[-1][2] > depth:
                    self._handlers.pop()
                if self._handlers and self._handlers[-1][2] == depth:
                    _target, _slot, _d = self._handlers.pop()
                    registers[_slot] = 1
                    pc = _target
                    continue
                # Round 15 diagnostics: on the uncaught path, name the
                # faulting opcode (the pc is already in most messages).
                # The innermost frame annotates first; the marker keeps
                # outer frames from appending their CALL site as well.
                # try/endtry still receives only code 1 (v2.12 contract).
                msg = str(trap)
                if "[op=" not in msg and cur_opcode is not None:
                    spec = OP_SPECS.get(cur_opcode)
                    name = spec[0] if spec else f"0x{cur_opcode:02X}"
                    msg = f"{msg} [op={name}]"
                raise ChaXVmTrap(msg) from trap