import unittest
from pathlib import Path

from chax_pl_compiler import (
    ConstantIR, FunctionIR, IRInstruction, ModuleIR, PackageIR, compile_package_ir,
)
from chax_pl_data import TYPE_U64, TYPE_UTF8
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


class MockCapabilityAdapter:
    def __init__(self):
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return CapabilityResult(
            0,
            value="ok",
            confidence=255,
            delta={"pc": "1", "adb": "1"},
            namespace=namespace,
            action=action,
        )


def make_action14_package(type_code, value):
    return PackageIR(
        module=ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 2,
                    (
                        IRInstruction("LOAD_CONST", (1, 1)),
                        IRInstruction("CAP_CALL", (0, 0x01, 0x14, 1, 1)),
                        IRInstruction("VERIFY", (0,)),
                        IRInstruction("RET", (0,)),
                    ),
                ),
            ),
        ),
        constants=(ConstantIR(1, type_code, value),),
    )


class ChaXPlCapabilityTypeTests(unittest.TestCase):
    def test_missing_runtime_type_validator_is_fail_closed(self):
        adapter = MockCapabilityAdapter()
        bytecode = compile_package_ir(make_action14_package(TYPE_UTF8, "Z"), registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "no runtime validator for capability arg type device_id"):
            vm.execute_package_bytes(bytecode)
        self.assertEqual([], adapter.calls)

    def test_wrong_runtime_type_is_rejected_before_adapter(self):
        adapter = MockCapabilityAdapter()
        bytecode = compile_package_ir(make_action14_package(TYPE_U64, 7), registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
            capability_type_validators={"device_id": lambda value: isinstance(value, str)},
        )
        with self.assertRaisesRegex(ChaXVmTrap, "capability arg device failed type device_id"):
            vm.execute_package_bytes(bytecode)
        self.assertEqual([], adapter.calls)

    def test_correct_runtime_type_reaches_adapter(self):
        adapter = MockCapabilityAdapter()
        bytecode = compile_package_ir(make_action14_package(TYPE_UTF8, "Z"), registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
            capability_type_validators={"device_id": lambda value: isinstance(value, str) and value == "Z"},
        )
        result = vm.execute_package_bytes(bytecode)
        self.assertEqual([(0x01, 0x14, ("Z",))], adapter.calls)
        self.assertTrue(result.return_value.ok)

    def test_runtime_type_validator_exception_is_fail_closed(self):
        adapter = MockCapabilityAdapter()
        bytecode = compile_package_ir(make_action14_package(TYPE_UTF8, "Z"), registry_path=REGISTRY)

        def broken_validator(value):
            raise RuntimeError("boom")

        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
            capability_type_validators={"device_id": broken_validator},
        )
        with self.assertRaisesRegex(ChaXVmTrap, "capability arg validator failed for type device_id"):
            vm.execute_package_bytes(bytecode)
        self.assertEqual([], adapter.calls)


if __name__ == "__main__":
    unittest.main()
