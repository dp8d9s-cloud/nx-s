from __future__ import annotations

import json
from pathlib import Path

from chax_pl_hir import NamedReadHIR, VerifiedReadHIR
from chax_pl_hir_arith import (
    ArithHIR,
    NamedArithmeticProgramHIR,
    NamedLiteralHIR,
    compile_named_arithmetic_program_hir,
)
from chax_pl_hir_expr import BoolExprHIR, CompareHIR
from chax_pl_hir_opt import compile_optimized_named_arithmetic_program_hir
from chax_pl_package import decode_package
from chax_pl_vm import CapabilityResult, ChaXReferenceVm


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def benchmark_program():
    read = NamedReadHIR(
        "battery",
        VerifiedReadHIR(
            namespace=0x01, action=0x16, delta_key="bat",
            value_kind="u64", predicate="none", failure_trap_code=0xA101,
        ),
    )
    return NamedArithmeticProgramHIR(
        reads=(read,),
        literals=(
            NamedLiteralHIR("one", "u64", 1),
            NamedLiteralHIR("two", "u64", 2),
            NamedLiteralHIR("six", "u64", 6),
            NamedLiteralHIR("seven", "u64", 7),
            NamedLiteralHIR("unused_token", "token", "UNUSED"),
        ),
        expressions=(
            ArithHIR("plus1", "add", "battery", right_name="one"),
            ArithHIR("plus1_dup", "add", "battery", right_name="one"),
            ArithHIR("const42", "mul", "six", right_name="seven"),
            CompareHIR("inc_ok", "battery", "lt", right_name="plus1"),
            CompareHIR("inc_ok_dup", "battery", "lt", right_name="plus1_dup"),
            CompareHIR("const_ok", "const42", "eq", right_literal=42),
            CompareHIR("dead_cmp", "battery", "lt", right_literal=101),
            BoolExprHIR("gate", "all", ("inc_ok", "const_ok")),
            BoolExprHIR("dead_bool", "not", ("gate",)),
        ),
        condition_name="gate", then_name="plus1_dup", else_name="battery",
    )


class BatteryAdapter:
    def __init__(self):
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return CapabilityResult(
            result_code=0, confidence=255, delta={"bat": "73"},
            namespace=namespace, action=action,
        )


def percent_reduction(before: int, after: int) -> float:
    return round((before - after) * 100.0 / before, 2)


def main() -> None:
    node = benchmark_program()
    raw = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
    optimized, report = compile_optimized_named_arithmetic_program_hir(
        node, registry_path=REGISTRY
    )

    raw_adapter = BatteryAdapter()
    opt_adapter = BatteryAdapter()
    raw_result = ChaXReferenceVm.from_registry(
        REGISTRY, capability_adapter=raw_adapter
    ).execute_package_bytes(raw)
    opt_result = ChaXReferenceVm.from_registry(
        REGISTRY, capability_adapter=opt_adapter
    ).execute_package_bytes(optimized)

    raw_package = decode_package(raw, allowed_capabilities={(0x01, 0x16)})
    opt_package = decode_package(
        optimized, allowed_capabilities={(0x01, 0x16)}
    )
    raw_regs = raw_package.module.functions[0].program.register_count
    opt_regs = opt_package.module.functions[0].program.register_count
    output = {
        "result_parity": raw_result.return_value == opt_result.return_value,
        "capability_trace_parity": raw_adapter.calls == opt_adapter.calls,
        "raw": {
            "bytes": len(raw),
            "registers": raw_regs,
            "steps": raw_result.steps,
        },
        "optimized": {
            "bytes": len(optimized),
            "registers": opt_regs,
            "steps": opt_result.steps,
        },
        "reduction_percent": {
            "bytes": percent_reduction(len(raw), len(optimized)),
            "registers": percent_reduction(raw_regs, opt_regs),
            "steps": percent_reduction(raw_result.steps, opt_result.steps),
        },
        "optimizer_report": report.__dict__,
        "result": opt_result.return_value,
        "capability_trace": opt_adapter.calls,
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
