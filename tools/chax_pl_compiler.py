from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Tuple

from chax_pl_bytecode import Instruction, OP_SPECS, Program, encode_program
from chax_pl_capabilities import CapabilityBinding, load_capability_bindings
from chax_pl_module import Function, Module, encode_module
from chax_pl_data import Constant, ConstantPool
from chax_pl_package import Package, encode_package


NAME_TO_OPCODE = {name: opcode for opcode, (name, _) in OP_SPECS.items()}


def _registry_contracts(
    registry_path: str | Path | None,
) -> tuple[dict[tuple[int, int], CapabilityBinding], frozenset[tuple[int, int]]]:
    if registry_path is None:
        return {}, frozenset()
    bindings = load_capability_bindings(registry_path)
    return bindings, frozenset(bindings.keys())


def _validate_program_capability_contracts(
    program: Program,
    bindings: dict[tuple[int, int], CapabilityBinding],
) -> None:
    for pc, instruction in enumerate(program.instructions):
        if instruction.opcode != 0x30:
            continue
        _, namespace, action, _, argc = instruction.operands
        binding = bindings.get((namespace, action))
        if binding is None:
            raise ValueError(
                f"capability {namespace:02X}:{action:02X} not present in registry at pc={pc}"
            )
        try:
            binding.validate_arity(argc)
        except ValueError as exc:
            raise ValueError(f"{exc} at pc={pc}") from exc



@dataclass(frozen=True)
class IRInstruction:
    name: str
    operands: Tuple[int, ...] = ()


@dataclass(frozen=True)
class ProgramIR:
    register_count: int
    instructions: Tuple[IRInstruction, ...]


def lower_program_ir(program_ir: ProgramIR) -> Program:
    lowered = []
    for index, instruction in enumerate(program_ir.instructions):
        try:
            opcode = NAME_TO_OPCODE[instruction.name]
        except KeyError as exc:
            raise ValueError(f"unknown IR instruction {instruction.name!r} at {index}") from exc
        lowered.append(Instruction(opcode, tuple(instruction.operands)))
    return Program(program_ir.register_count, tuple(lowered))


def compile_program_ir(
    program_ir: ProgramIR,
    *,
    registry_path: str | Path | None = None,
) -> bytes:
    program = lower_program_ir(program_ir)
    bindings, allowed = _registry_contracts(registry_path)
    if bindings:
        _validate_program_capability_contracts(program, bindings)
    return encode_program(program, allowed)


@dataclass(frozen=True)
class FunctionIR:
    function_id: int
    arg_count: int
    register_count: int
    instructions: Tuple[IRInstruction, ...]


@dataclass(frozen=True)
class ModuleIR:
    entry_function_id: int
    functions: Tuple[FunctionIR, ...]


def lower_function_ir(function_ir: FunctionIR) -> Function:
    program = lower_program_ir(
        ProgramIR(function_ir.register_count, function_ir.instructions)
    )
    return Function(
        function_id=function_ir.function_id,
        arg_count=function_ir.arg_count,
        program=program,
    )


def compile_module_ir(
    module_ir: ModuleIR,
    *,
    registry_path: str | Path | None = None,
    allow_entry_args: bool = False,
) -> bytes:
    bindings, allowed = _registry_contracts(registry_path)
    module = Module(
        entry_function_id=module_ir.entry_function_id,
        functions=tuple(lower_function_ir(function) for function in module_ir.functions),
    )
    if bindings:
        for function in module.functions:
            _validate_program_capability_contracts(function.program, bindings)
    return encode_module(
        module,
        allowed,
        allow_entry_args=allow_entry_args,
    )


@dataclass(frozen=True)
class ConstantIR:
    constant_id: int
    type_code: int
    value: object


@dataclass(frozen=True)
class PackageIR:
    module: ModuleIR
    constants: Tuple[ConstantIR, ...]


def compile_package_ir(
    package_ir: PackageIR,
    *,
    registry_path: str | Path | None = None,
    allow_entry_args: bool = False,
) -> bytes:
    bindings, allowed = _registry_contracts(registry_path)
    module = Module(
        entry_function_id=package_ir.module.entry_function_id,
        functions=tuple(
            lower_function_ir(function) for function in package_ir.module.functions
        ),
    )
    if bindings:
        for function in module.functions:
            _validate_program_capability_contracts(function.program, bindings)
    constants = ConstantPool(
        tuple(
            Constant(item.constant_id, item.type_code, item.value)
            for item in package_ir.constants
        )
    )
    return encode_package(
        Package(module, constants),
        allowed,
        allow_entry_args=allow_entry_args,
    )
