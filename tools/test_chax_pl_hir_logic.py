import unittest
from pathlib import Path

from chax_pl_hir import (
    ReadLogicHIR,
    VerifiedReadHIR,
    compile_read_logic_hir,
    lower_read_logic_to_package_ir,
)
from chax_pl_package import decode_package
from chax_pl_vm import CapabilityResult, ChaXReferenceVm


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def battery_predicate(limit=101):
    return VerifiedReadHIR(
        namespace=0x01,
        action=0x16,
        delta_key="bat",
        value_kind="u64",
        predicate="u64_lt",
        predicate_value=limit,
        failure_trap_code=0x1602,
    )


def display_predicate(expected="ON"):
    return VerifiedReadHIR(
        namespace=0x03,
        action=0x17,
        delta_key="disp",
        value_kind="token",
        predicate="token_eq",
        predicate_value=expected,
        failure_trap_code=0x1702,
    )


class MultiAdapter:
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


class ChaXPlHigherIrLogicTests(unittest.TestCase):
    def run_logic(self, node, adapter):
        package = compile_read_logic_hir(node, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        return vm.execute_package_bytes(package).return_value

    def test_all_true_calls_children_in_source_order(self):
        adapter = MultiAdapter(battery="78", display="ON")
        node = ReadLogicHIR(
            "all",
            (battery_predicate(), display_predicate("ON")),
        )
        self.assertEqual(1, self.run_logic(node, adapter))
        self.assertEqual(
            [(0x01, 0x16, ()), (0x03, 0x17, ())],
            adapter.calls,
        )

    def test_all_short_circuits_on_first_false(self):
        adapter = MultiAdapter(battery="78", display="ON")
        node = ReadLogicHIR(
            "all",
            (battery_predicate(1), display_predicate("ON")),
        )
        self.assertEqual(0, self.run_logic(node, adapter))
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)

    def test_any_short_circuits_on_first_true(self):
        adapter = MultiAdapter(battery="78", display="OFF")
        node = ReadLogicHIR(
            "any",
            (battery_predicate(101), display_predicate("ON")),
        )
        self.assertEqual(1, self.run_logic(node, adapter))
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)

    def test_any_evaluates_second_when_first_false(self):
        adapter = MultiAdapter(battery="78", display="ON")
        node = ReadLogicHIR(
            "any",
            (battery_predicate(1), display_predicate("ON")),
        )
        self.assertEqual(1, self.run_logic(node, adapter))
        self.assertEqual(
            [(0x01, 0x16, ()), (0x03, 0x17, ())],
            adapter.calls,
        )

    def test_lowering_is_deterministic(self):
        node = ReadLogicHIR(
            "all",
            (battery_predicate(), display_predicate("ON")),
        )
        a = compile_read_logic_hir(node, registry_path=REGISTRY)
        b = compile_read_logic_hir(node, registry_path=REGISTRY)
        self.assertEqual(a, b)

    def test_main_uses_only_structured_control_opcodes(self):
        node = ReadLogicHIR(
            "all",
            (battery_predicate(), display_predicate("ON")),
        )
        package_ir = lower_read_logic_to_package_ir(node, registry_path=REGISTRY)
        main = package_ir.module.functions[0]
        self.assertEqual(
            {"CALL", "JMP_IF", "U64_CONST", "RET"},
            {item.name for item in main.instructions},
        )

    def test_constants_are_globally_unique_and_source_ordered(self):
        node = ReadLogicHIR(
            "all",
            (battery_predicate(), display_predicate("ON")),
        )
        package = decode_package(
            compile_read_logic_hir(node, registry_path=REGISTRY),
            allowed_capabilities={(0x01, 0x16), (0x03, 0x17)},
        )
        ids = [item.constant_id for item in package.constants.constants]
        values = [item.value for item in package.constants.constants]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(["bat", "disp", "ON"], values)

    def test_scalar_child_is_rejected(self):
        scalar = VerifiedReadHIR(
            namespace=0x03,
            action=0x17,
            delta_key="disp",
            value_kind="token",
            predicate="none",
        )
        with self.assertRaisesRegex(ValueError, "must return boolean"):
            compile_read_logic_hir(
                ReadLogicHIR("all", (scalar,)),
                registry_path=REGISTRY,
            )

    def test_empty_and_unknown_operator_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "1..64 predicates"):
            compile_read_logic_hir(ReadLogicHIR("all", ()), registry_path=REGISTRY)
        with self.assertRaisesRegex(ValueError, "unsupported HIR READ_LOGIC operator"):
            compile_read_logic_hir(
                ReadLogicHIR("xor", (battery_predicate(),)),
                registry_path=REGISTRY,
            )


if __name__ == "__main__":
    unittest.main()
