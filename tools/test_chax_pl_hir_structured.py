import unittest
from pathlib import Path

from chax_pl_hir import (
    NamedReadHIR,
    StructuredProgramHIR,
    VerifiedReadHIR,
    compile_structured_program_hir,
    lower_structured_program_to_package_ir,
)
from chax_pl_package import decode_package
from chax_pl_vm import CapabilityResult, ChaXReferenceVm


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def display_condition(expected="ON"):
    return VerifiedReadHIR(
        namespace=0x03,
        action=0x17,
        delta_key="disp",
        value_kind="token",
        predicate="token_eq",
        predicate_value=expected,
        failure_trap_code=0x3101,
    )


def battery_scalar(trap_code):
    return VerifiedReadHIR(
        namespace=0x01,
        action=0x16,
        delta_key="bat",
        value_kind="u64",
        predicate="none",
        failure_trap_code=trap_code,
    )


def structured_program():
    return StructuredProgramHIR(
        bindings=(
            NamedReadHIR("is_on", display_condition("ON")),
            NamedReadHIR("then_bat", battery_scalar(0x3102)),
            NamedReadHIR("else_bat", battery_scalar(0x3103)),
        ),
        condition_name="is_on",
        then_name="then_bat",
        else_name="else_bat",
    )


class SequencedAdapter:
    def __init__(self, *, display="ON", batteries=("70", "80")):
        self.display = display
        self.batteries = list(batteries)
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        if (namespace, action) == (0x03, 0x17):
            return CapabilityResult(
                result_code=0,
                confidence=255,
                delta={"disp": self.display},
                namespace=namespace,
                action=action,
            )
        if (namespace, action) == (0x01, 0x16):
            value = self.batteries.pop(0)
            return CapabilityResult(
                result_code=0,
                confidence=255,
                delta={"bat": value},
                namespace=namespace,
                action=action,
            )
        raise AssertionError("unexpected capability")


class ChaXPlStructuredHirTests(unittest.TestCase):
    def run_program(self, *, display):
        payload = compile_structured_program_hir(
            structured_program(),
            registry_path=REGISTRY,
        )
        adapter = SequencedAdapter(display=display)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_package_bytes(payload)
        return result.return_value, adapter.calls

    def test_true_condition_returns_then_named_value(self):
        value, calls = self.run_program(display="ON")
        self.assertEqual(70, value)
        self.assertEqual(
            [(0x03, 0x17, ()), (0x01, 0x16, ()), (0x01, 0x16, ())],
            calls,
        )

    def test_false_condition_returns_else_named_value(self):
        value, calls = self.run_program(display="OFF")
        self.assertEqual(80, value)
        self.assertEqual(
            [(0x03, 0x17, ()), (0x01, 0x16, ()), (0x01, 0x16, ())],
            calls,
        )

    def test_lowering_is_deterministic(self):
        a = compile_structured_program_hir(structured_program(), registry_path=REGISTRY)
        b = compile_structured_program_hir(structured_program(), registry_path=REGISTRY)
        self.assertEqual(a, b)

    def test_main_is_sequence_then_conditional_return_only(self):
        package_ir = lower_structured_program_to_package_ir(
            structured_program(),
            registry_path=REGISTRY,
        )
        main = package_ir.module.functions[0]
        self.assertEqual(
            ["CALL", "CALL", "CALL", "JMP_IF", "RET", "RET"],
            [item.name for item in main.instructions],
        )
        self.assertEqual(3, main.register_count)

    def test_package_contains_main_plus_three_private_functions(self):
        package = decode_package(
            compile_structured_program_hir(structured_program(), registry_path=REGISTRY),
            allowed_capabilities={(0x01, 0x16), (0x03, 0x17)},
        )
        self.assertEqual({0, 1, 2, 3}, {f.function_id for f in package.module.functions})

    def test_duplicate_binding_name_is_rejected(self):
        node = StructuredProgramHIR(
            bindings=(
                NamedReadHIR("dup", display_condition()),
                NamedReadHIR("dup", battery_scalar(1)),
            ),
            condition_name="dup",
            then_name="dup",
            else_name="dup",
        )
        with self.assertRaisesRegex(ValueError, "duplicate HIR binding name"):
            compile_structured_program_hir(node, registry_path=REGISTRY)

    def test_unknown_reference_is_rejected(self):
        node = structured_program()
        node = StructuredProgramHIR(
            bindings=node.bindings,
            condition_name=node.condition_name,
            then_name="missing",
            else_name=node.else_name,
        )
        with self.assertRaisesRegex(ValueError, "references unknown binding"):
            compile_structured_program_hir(node, registry_path=REGISTRY)

    def test_condition_must_be_boolean(self):
        node = StructuredProgramHIR(
            bindings=(
                NamedReadHIR("condition", battery_scalar(1)),
                NamedReadHIR("then_bat", battery_scalar(2)),
                NamedReadHIR("else_bat", battery_scalar(3)),
            ),
            condition_name="condition",
            then_name="then_bat",
            else_name="else_bat",
        )
        with self.assertRaisesRegex(ValueError, "condition must be boolean"):
            compile_structured_program_hir(node, registry_path=REGISTRY)

    def test_branch_result_kinds_must_match(self):
        node = StructuredProgramHIR(
            bindings=(
                NamedReadHIR("condition", display_condition()),
                NamedReadHIR("then_bat", battery_scalar(2)),
                NamedReadHIR(
                    "else_disp",
                    VerifiedReadHIR(
                        namespace=0x03,
                        action=0x17,
                        delta_key="disp",
                        value_kind="token",
                        predicate="none",
                        failure_trap_code=3,
                    ),
                ),
            ),
            condition_name="condition",
            then_name="then_bat",
            else_name="else_disp",
        )
        with self.assertRaisesRegex(ValueError, "branch result kinds must match"):
            compile_structured_program_hir(node, registry_path=REGISTRY)

    def test_binding_names_must_be_safe_tokens(self):
        node = StructuredProgramHIR(
            bindings=(
                NamedReadHIR("bad name!", display_condition()),
                NamedReadHIR("then_bat", battery_scalar(2)),
                NamedReadHIR("else_bat", battery_scalar(3)),
            ),
            condition_name="bad name!",
            then_name="then_bat",
            else_name="else_bat",
        )
        with self.assertRaisesRegex(ValueError, "must be SAFE_TOKEN"):
            compile_structured_program_hir(node, registry_path=REGISTRY)


if __name__ == "__main__":
    unittest.main()
