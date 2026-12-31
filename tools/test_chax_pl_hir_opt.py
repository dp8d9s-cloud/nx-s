import unittest
from pathlib import Path

from chax_pl_hir import NamedReadHIR, U64_MAX, VerifiedReadHIR
from chax_pl_hir_arith import (
    ArithHIR,
    NamedArithmeticProgramHIR,
    NamedLiteralHIR,
    compile_named_arithmetic_program_hir,
)
from chax_pl_hir_expr import BoolExprHIR, CompareHIR
from chax_pl_hir_opt import (
    compile_optimized_named_arithmetic_program_hir,
    optimize_named_arithmetic_program,
)
from chax_pl_package import decode_package
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def battery_read(name="battery"):
    return NamedReadHIR(
        name,
        VerifiedReadHIR(
            namespace=0x01, action=0x16, delta_key="bat",
            value_kind="u64", predicate="none", failure_trap_code=0x9101,
        ),
    )
def display_read(name="display"):
    return NamedReadHIR(
        name,
        VerifiedReadHIR(
            namespace=0x03, action=0x17, delta_key="disp",
            value_kind="token", predicate="none", failure_trap_code=0x9102,
        ),
    )


class TraceAdapter:
    def __init__(self, battery="73", display="ON"):
        self.battery = battery
        self.display = display
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        if (namespace, action) == (0x01, 0x16):
            return CapabilityResult(
                result_code=0, confidence=255, delta={"bat": self.battery},
                namespace=namespace, action=action,
            )
        if (namespace, action) == (0x03, 0x17):
            return CapabilityResult(
                result_code=0, confidence=255, delta={"disp": self.display},
                namespace=namespace, action=action,
            )
        raise AssertionError("unexpected capability")


def optimization_program():
    return NamedArithmeticProgramHIR(
        reads=(battery_read(),),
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
        condition_name="gate",
        then_name="plus1_dup",
        else_name="battery",
    )


def overflow_program():
    return NamedArithmeticProgramHIR(
        reads=(),
        literals=(
            NamedLiteralHIR("max", "u64", U64_MAX),
            NamedLiteralHIR("one", "u64", 1),
        ),
        expressions=(
            ArithHIR("bad", "add", "max", right_name="one"),
            CompareHIR("ok", "bad", "eq", right_name="bad"),
        ),
        condition_name="ok", then_name="bad", else_name="bad",
    )


def divzero_program():
    return NamedArithmeticProgramHIR(
        reads=(),
        literals=(
            NamedLiteralHIR("ten", "u64", 10),
            NamedLiteralHIR("zero", "u64", 0),
        ),
        expressions=(
            ArithHIR("bad", "div", "ten", right_name="zero"),
            CompareHIR("ok", "bad", "eq", right_name="bad"),
        ),
        condition_name="ok", then_name="bad", else_name="bad",
    )


class ChaXPlOptimizerTests(unittest.TestCase):
    def execute(self, payload, adapter=None):
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        return vm.execute_package_bytes(payload)

    def test_optimizer_reduces_realistic_program_and_preserves_trace(self):
        node = optimization_program()
        raw = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
        opt, report = compile_optimized_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        raw_adapter = TraceAdapter()
        opt_adapter = TraceAdapter()
        raw_result = self.execute(raw, raw_adapter)
        opt_result = self.execute(opt, opt_adapter)
        self.assertEqual(raw_result.return_value, opt_result.return_value)
        self.assertEqual(raw_adapter.calls, opt_adapter.calls)
        self.assertEqual([(0x01, 0x16, ())], opt_adapter.calls)
        self.assertLess(len(opt), len(raw))
        self.assertLess(opt_result.steps, raw_result.steps)
        raw_pkg = decode_package(raw, allowed_capabilities={(0x01, 0x16)})
        opt_pkg = decode_package(opt, allowed_capabilities={(0x01, 0x16)})
        self.assertLess(
            opt_pkg.module.functions[0].program.register_count,
            raw_pkg.module.functions[0].program.register_count,
        )
        self.assertGreaterEqual(report.constant_folds, 1)
        self.assertGreaterEqual(report.cse_eliminations, 2)
        self.assertGreaterEqual(report.dead_expressions, 2)
        self.assertGreaterEqual(report.dead_literals, 1)

    def test_optimizer_is_deterministic(self):
        node = optimization_program()
        a, report_a = compile_optimized_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        b, report_b = compile_optimized_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        self.assertEqual(a, b)
        self.assertEqual(report_a, report_b)

    def test_unused_capability_read_is_retained_in_source_order(self):
        node = NamedArithmeticProgramHIR(
            reads=(battery_read(), display_read()),
            literals=(),
            expressions=(
                CompareHIR("cond", "battery", "eq", right_name="battery"),
            ),
            condition_name="cond",
            then_name="battery",
            else_name="battery",
        )
        optimized = optimize_named_arithmetic_program(node, registry_path=REGISTRY)
        self.assertEqual(node.reads, optimized.program.reads)

        raw = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
        opt, _ = compile_optimized_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        raw_adapter = TraceAdapter()
        opt_adapter = TraceAdapter()
        raw_result = self.execute(raw, raw_adapter)
        opt_result = self.execute(opt, opt_adapter)
        self.assertEqual(raw_result.return_value, opt_result.return_value)
        self.assertEqual(
            [(0x01, 0x16, ()), (0x03, 0x17, ())],
            raw_adapter.calls,
        )
        self.assertEqual(raw_adapter.calls, opt_adapter.calls)

    def test_constant_fold_removes_safe_arithmetic(self):
        result = optimize_named_arithmetic_program(
            optimization_program(), registry_path=REGISTRY
        )
        self.assertIn(
            NamedLiteralHIR("const42", "u64", 42),
            result.program.literals,
        )
        self.assertNotIn(
            "const42",
            [expr.name for expr in result.program.expressions if isinstance(expr, ArithHIR)],
        )
    def test_cse_aliases_duplicate_result_name(self):
        result = optimize_named_arithmetic_program(
            optimization_program(), registry_path=REGISTRY
        )
        self.assertEqual("plus1", result.program.then_name)
        names = [expr.name for expr in result.program.expressions]
        self.assertNotIn("plus1_dup", names)
        self.assertNotIn("inc_ok_dup", names)

    def test_dead_total_expressions_and_literals_are_removed(self):
        result = optimize_named_arithmetic_program(
            optimization_program(), registry_path=REGISTRY
        )
        expr_names = [expr.name for expr in result.program.expressions]
        literal_names = [literal.name for literal in result.program.literals]
        self.assertNotIn("dead_cmp", expr_names)
        self.assertNotIn("dead_bool", expr_names)
        self.assertNotIn("unused_token", literal_names)
        self.assertNotIn("six", literal_names)
        self.assertNotIn("seven", literal_names)

    def test_overflow_trap_is_preserved(self):
        node = overflow_program()
        raw = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
        opt, report = compile_optimized_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        self.assertEqual(0, report.constant_folds)
        with self.assertRaises(ChaXVmTrap) as raw_ctx:
            self.execute(raw)
        with self.assertRaises(ChaXVmTrap) as opt_ctx:
            self.execute(opt)
        self.assertEqual(str(raw_ctx.exception), str(opt_ctx.exception))

    def test_divzero_trap_is_preserved(self):
        node = divzero_program()
        raw = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
        opt, report = compile_optimized_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        self.assertEqual(0, report.constant_folds)
        with self.assertRaises(ChaXVmTrap) as raw_ctx:
            self.execute(raw)
        with self.assertRaises(ChaXVmTrap) as opt_ctx:
            self.execute(opt)
        self.assertEqual(str(raw_ctx.exception), str(opt_ctx.exception))

    def test_nonfolded_unused_arithmetic_is_not_deleted(self):
        node = NamedArithmeticProgramHIR(
            reads=(battery_read(),),
            literals=(NamedLiteralHIR("one", "u64", 1),),
            expressions=(
                ArithHIR("may_overflow", "add", "battery", right_name="one"),
                CompareHIR("cond", "battery", "eq", right_name="battery"),
            ),
            condition_name="cond",
            then_name="battery",
            else_name="battery",
        )
        result = optimize_named_arithmetic_program(node, registry_path=REGISTRY)
        self.assertIn(
            "may_overflow",
            [expr.name for expr in result.program.expressions],
        )


if __name__ == "__main__":
    unittest.main()
