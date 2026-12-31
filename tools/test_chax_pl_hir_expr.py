import unittest
from pathlib import Path

from chax_pl_hir import NamedReadHIR, VerifiedReadHIR
from chax_pl_hir_expr import (
    BoolExprHIR,
    CompareHIR,
    NamedExpressionProgramHIR,
    compile_named_expression_program_hir,
    lower_named_expression_program_to_package_ir,
)
from chax_pl_vm import CapabilityResult, ChaXReferenceVm


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def battery_read(name="battery"):
    return NamedReadHIR(
        name,
        VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="bat",
            value_kind="u64",
            predicate="none",
            failure_trap_code=0x5101,
        ),
    )


def display_read(name="display"):
    return NamedReadHIR(
        name,
        VerifiedReadHIR(
            namespace=0x03,
            action=0x17,
            delta_key="disp",
            value_kind="token",
            predicate="none",
            failure_trap_code=0x5102,
        ),
    )


def battery_reuse_program():
    return NamedExpressionProgramHIR(
        reads=(battery_read(),),
        expressions=(
            CompareHIR("lt20", "battery", "lt", right_literal=20),
            CompareHIR("lt101", "battery", "lt", right_literal=101),
            CompareHIR("eq_self", "battery", "eq", right_name="battery"),
            BoolExprHIR("not_low", "not", ("lt20",)),
            BoolExprHIR("valid", "all", ("lt101", "eq_self")),
            BoolExprHIR("gate", "all", ("valid", "not_low")),
        ),
        condition_name="gate",
        then_name="battery",
        else_name="battery",
    )


class CountingAdapter:
    def __init__(self, *, battery="78", display="ON"):
        self.battery = battery
        self.display = display
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        if (namespace, action) == (0x01, 0x16):
            return CapabilityResult(
                result_code=0,
                confidence=255,
                delta={"bat": self.battery},
                namespace=namespace,
                action=action,
            )
        if (namespace, action) == (0x03, 0x17):
            return CapabilityResult(
                result_code=0,
                confidence=255,
                delta={"disp": self.display},
                namespace=namespace,
                action=action,
            )
        raise AssertionError("unexpected capability")


class ChaXPlNamedExpressionTests(unittest.TestCase):
    def execute(self, node, adapter):
        payload = compile_named_expression_program_hir(
            node, registry_path=REGISTRY
        )
        vm = ChaXReferenceVm.from_registry(
            REGISTRY, capability_adapter=adapter
        )
        return vm.execute_package_bytes(payload).return_value

    def test_one_battery_read_drives_multiple_expressions_once(self):
        adapter = CountingAdapter(battery="78")
        result = self.execute(battery_reuse_program(), adapter)
        self.assertEqual(78, result)
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)

    def test_boolean_result_from_reused_battery_value(self):
        node = battery_reuse_program()
        node = NamedExpressionProgramHIR(
            reads=node.reads,
            expressions=node.expressions,
            condition_name="valid",
            then_name="eq_self",
            else_name="lt20",
        )
        adapter = CountingAdapter(battery="78")
        self.assertEqual(1, self.execute(node, adapter))
        self.assertEqual(1, len(adapter.calls))

    def test_token_compare_literal_reuses_display_read(self):
        node = NamedExpressionProgramHIR(
            reads=(display_read(),),
            expressions=(
                CompareHIR("is_on", "display", "eq", right_literal="ON"),
                BoolExprHIR("not_on", "not", ("is_on",)),
                BoolExprHIR("either", "any", ("is_on", "not_on")),
            ),
            condition_name="either",
            then_name="display",
            else_name="display",
        )
        adapter = CountingAdapter(display="ON")
        self.assertEqual("ON", self.execute(node, adapter))
        self.assertEqual([(0x03, 0x17, ())], adapter.calls)

    def test_lowering_is_deterministic(self):
        node = battery_reuse_program()
        a = compile_named_expression_program_hir(node, registry_path=REGISTRY)
        b = compile_named_expression_program_hir(node, registry_path=REGISTRY)
        self.assertEqual(a, b)

    def test_main_contains_one_call_for_one_read(self):
        package_ir = lower_named_expression_program_to_package_ir(
            battery_reuse_program(), registry_path=REGISTRY
        )
        main = package_ir.module.functions[0]
        self.assertEqual(1, sum(i.name == "CALL" for i in main.instructions))
        self.assertIn("I64_LT", {i.name for i in main.instructions})
        self.assertIn("I64_EQ", {i.name for i in main.instructions})

    def test_missing_compare_name_is_rejected(self):
        node = NamedExpressionProgramHIR(
            reads=(battery_read(),),
            expressions=(
                CompareHIR("bad", "missing", "lt", right_literal=20),
            ),
            condition_name="bad",
            then_name="bad",
            else_name="bad",
        )
        with self.assertRaisesRegex(ValueError, "unknown name"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)

    def test_named_compare_type_mismatch_is_rejected(self):
        node = NamedExpressionProgramHIR(
            reads=(battery_read(), display_read()),
            expressions=(
                CompareHIR("bad", "battery", "eq", right_name="display"),
            ),
            condition_name="bad",
            then_name="bad",
            else_name="bad",
        )
        with self.assertRaisesRegex(ValueError, "operand kinds must match"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)

    def test_unsafe_token_literal_is_rejected(self):
        node = NamedExpressionProgramHIR(
            reads=(display_read(),),
            expressions=(
                CompareHIR(
                    "bad", "display", "eq", right_literal="bad token!"
                ),
            ),
            condition_name="bad",
            then_name="bad",
            else_name="bad",
        )
        with self.assertRaisesRegex(ValueError, "must be SAFE_TOKEN"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)

    def test_predicated_read_is_rejected(self):
        read = NamedReadHIR(
            "battery",
            VerifiedReadHIR(
                namespace=0x01, action=0x16, delta_key="bat",
                value_kind="u64", predicate="u64_lt", predicate_value=50,
            ),
        )
        node = NamedExpressionProgramHIR(
            reads=(read,),
            expressions=(
                CompareHIR("x", "battery", "lt", right_literal=20),
            ),
            condition_name="x", then_name="x", else_name="x",
        )
        with self.assertRaisesRegex(ValueError, "predicate=none"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)

    def test_bool_inputs_must_be_boolean(self):
        node = NamedExpressionProgramHIR(
            reads=(battery_read(),),
            expressions=(
                BoolExprHIR("bad", "all", ("battery",)),
            ),
            condition_name="bad", then_name="bad", else_name="bad",
        )
        with self.assertRaisesRegex(ValueError, "must be boolean"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)

    def test_duplicate_names_are_rejected(self):
        node = NamedExpressionProgramHIR(
            reads=(battery_read(),),
            expressions=(
                CompareHIR("battery", "battery", "lt", right_literal=20),
            ),
            condition_name="battery", then_name="battery", else_name="battery",
        )
        with self.assertRaisesRegex(ValueError, "duplicate HIR name"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)

    def test_branch_result_kinds_must_match(self):
        node = NamedExpressionProgramHIR(
            reads=(battery_read(),),
            expressions=(
                CompareHIR("cond", "battery", "lt", right_literal=101),
            ),
            condition_name="cond",
            then_name="battery",
            else_name="cond",
        )
        with self.assertRaisesRegex(ValueError, "branch result kinds must match"):
            compile_named_expression_program_hir(node, registry_path=REGISTRY)


if __name__ == "__main__":
    unittest.main()
