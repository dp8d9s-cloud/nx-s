import unittest
from pathlib import Path

from chax_pl_hir import NamedReadHIR, U64_MAX, VerifiedReadHIR
from chax_pl_hir_arith import (
    ARITH_DIV_ZERO_TRAP_CODE,
    ARITH_RANGE_TRAP_CODE,
    ArithHIR,
    NamedArithmeticProgramHIR,
    NamedLiteralHIR,
    compile_named_arithmetic_program_hir,
    lower_named_arithmetic_program_to_package_ir,
)
from chax_pl_hir_expr import BoolExprHIR, CompareHIR
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def battery_read():
    return NamedReadHIR(
        "battery",
        VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="bat",
            value_kind="u64",
            predicate="none",
            failure_trap_code=0x7101,
        ),
    )


class BatteryAdapter:
    def __init__(self, level="73"):
        self.level = level
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return CapabilityResult(
            result_code=0,
            confidence=255,
            delta={"bat": self.level},
            namespace=namespace,
            action=action,
        )


def reuse_program():
    return NamedArithmeticProgramHIR(
        reads=(battery_read(),),
        literals=(
            NamedLiteralHIR("two", "u64", 2),
            NamedLiteralHIR("ten", "u64", 10),
        ),
        expressions=(
            ArithHIR("doubled", "mul", "battery", right_name="two"),
            ArithHIR("plus10", "add", "battery", right_name="ten"),
            ArithHIR("half", "div", "battery", right_literal=2),
            CompareHIR("double_ok", "doubled", "lt", right_literal=200),
            CompareHIR("plus_ok", "plus10", "lt", right_literal=100),
            CompareHIR("half_ok", "half", "eq", right_literal=36),
            BoolExprHIR(
                "all_ok", "all", ("double_ok", "plus_ok", "half_ok")
            ),
        ),
        condition_name="all_ok",
        then_name="doubled",
        else_name="battery",
    )


def pure_arith_program(
    *,
    literals,
    expression,
    condition=None,
):
    condition = condition or CompareHIR(
        "cond", expression.name, "eq", right_name=expression.name
    )
    return NamedArithmeticProgramHIR(
        reads=(),
        literals=tuple(literals),
        expressions=(expression, condition),
        condition_name=condition.name,
        then_name=expression.name,
        else_name=expression.name,
    )


class ChaXPlNamedArithmeticTests(unittest.TestCase):
    def execute(self, node, adapter=None):
        payload = compile_named_arithmetic_program_hir(
            node, registry_path=REGISTRY
        )
        vm = ChaXReferenceVm.from_registry(
            REGISTRY, capability_adapter=adapter
        )
        return vm.execute_package_bytes(payload).return_value

    def test_one_battery_read_feeds_multiple_arithmetic_and_logic(self):
        adapter = BatteryAdapter("73")
        result = self.execute(reuse_program(), adapter)
        self.assertEqual(146, result)
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)

    def test_division_truncates_toward_zero_for_u64(self):
        node = pure_arith_program(
            literals=(NamedLiteralHIR("n", "u64", 73),),
            expression=ArithHIR("half", "div", "n", right_literal=2),
        )
        self.assertEqual(36, self.execute(node))

    def test_add_overflow_traps(self):
        node = pure_arith_program(
            literals=(NamedLiteralHIR("max", "u64", U64_MAX),),
            expression=ArithHIR("overflow", "add", "max", right_literal=1),
        )
        with self.assertRaises(ChaXVmTrap) as ctx:
            self.execute(node)
        self.assertIn(str(ARITH_RANGE_TRAP_CODE), str(ctx.exception))

    def test_multiply_overflow_traps(self):
        node = pure_arith_program(
            literals=(NamedLiteralHIR("max", "u64", U64_MAX),),
            expression=ArithHIR("overflow", "mul", "max", right_literal=2),
        )
        with self.assertRaises(ChaXVmTrap) as ctx:
            self.execute(node)
        self.assertIn(str(ARITH_RANGE_TRAP_CODE), str(ctx.exception))

    def test_sub_underflow_traps(self):
        node = pure_arith_program(
            literals=(
                NamedLiteralHIR("zero", "u64", 0),
                NamedLiteralHIR("one", "u64", 1),
            ),
            expression=ArithHIR(
                "underflow", "sub", "zero", right_name="one"
            ),
        )
        with self.assertRaises(ChaXVmTrap) as ctx:
            self.execute(node)
        self.assertIn(str(ARITH_RANGE_TRAP_CODE), str(ctx.exception))

    def test_named_zero_divisor_traps_before_vm_divide(self):
        node = pure_arith_program(
            literals=(
                NamedLiteralHIR("ten", "u64", 10),
                NamedLiteralHIR("zero", "u64", 0),
            ),
            expression=ArithHIR("bad", "div", "ten", right_name="zero"),
        )
        with self.assertRaises(ChaXVmTrap) as ctx:
            self.execute(node)
        self.assertIn(str(ARITH_DIV_ZERO_TRAP_CODE), str(ctx.exception))

    def test_literal_zero_divisor_is_compile_time_rejected(self):
        node = pure_arith_program(
            literals=(NamedLiteralHIR("ten", "u64", 10),),
            expression=ArithHIR("bad", "div", "ten", right_literal=0),
        )
        with self.assertRaisesRegex(ValueError, "divide-by-zero literal"):
            compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)

    def test_u64_literal_range_is_checked(self):
        node = NamedArithmeticProgramHIR(
            reads=(),
            literals=(NamedLiteralHIR("too_big", "u64", U64_MAX + 1),),
            expressions=(
                CompareHIR("cond", "too_big", "eq", right_literal=0),
            ),
            condition_name="cond", then_name="cond", else_name="cond",
        )
        with self.assertRaisesRegex(ValueError, "must be u64"):
            compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)

    def test_token_literal_must_be_safe_token(self):
        node = NamedArithmeticProgramHIR(
            reads=(),
            literals=(NamedLiteralHIR("tok", "token", "bad token!"),),
            expressions=(
                CompareHIR("cond", "tok", "eq", right_literal="OK"),
            ),
            condition_name="cond", then_name="tok", else_name="tok",
        )
        with self.assertRaisesRegex(ValueError, "must be SAFE_TOKEN"):
            compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)

    def test_arithmetic_requires_u64_operands(self):
        node = NamedArithmeticProgramHIR(
            reads=(),
            literals=(
                NamedLiteralHIR("tok", "token", "ON"),
                NamedLiteralHIR("one", "u64", 1),
            ),
            expressions=(
                ArithHIR("bad", "add", "tok", right_name="one"),
                CompareHIR("cond", "one", "eq", right_literal=1),
            ),
            condition_name="cond", then_name="one", else_name="one",
        )
        with self.assertRaisesRegex(ValueError, "left operand must be u64"):
            compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)

    def test_missing_arithmetic_name_is_rejected(self):
        node = NamedArithmeticProgramHIR(
            reads=(),
            literals=(NamedLiteralHIR("one", "u64", 1),),
            expressions=(
                ArithHIR("bad", "add", "missing", right_name="one"),
                CompareHIR("cond", "one", "eq", right_literal=1),
            ),
            condition_name="cond", then_name="one", else_name="one",
        )
        with self.assertRaisesRegex(ValueError, "unknown name"):
            compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)

    def test_named_literal_can_be_returned(self):
        node = NamedArithmeticProgramHIR(
            reads=(),
            literals=(
                NamedLiteralHIR("answer", "u64", 42),
                NamedLiteralHIR("one", "u64", 1),
            ),
            expressions=(
                CompareHIR("cond", "one", "eq", right_literal=1),
            ),
            condition_name="cond",
            then_name="answer",
            else_name="answer",
        )
        self.assertEqual(42, self.execute(node))

    def test_named_token_literal_can_be_returned(self):
        node = NamedArithmeticProgramHIR(
            reads=(),
            literals=(
                NamedLiteralHIR("state", "token", "ON"),
            ),
            expressions=(
                CompareHIR("cond", "state", "eq", right_literal="ON"),
            ),
            condition_name="cond",
            then_name="state",
            else_name="state",
        )
        self.assertEqual("ON", self.execute(node))

    def test_lowering_is_deterministic(self):
        node = reuse_program()
        a = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
        b = compile_named_arithmetic_program_hir(node, registry_path=REGISTRY)
        self.assertEqual(a, b)

    def test_one_read_means_one_main_call(self):
        package_ir = lower_named_arithmetic_program_to_package_ir(
            reuse_program(), registry_path=REGISTRY
        )
        main = package_ir.module.functions[0]
        self.assertEqual(1, sum(i.name == "CALL" for i in main.instructions))
        names = {i.name for i in main.instructions}
        self.assertTrue({"I64_ADD", "I64_MUL", "I64_DIV"}.issubset(names))


if __name__ == "__main__":
    unittest.main()
