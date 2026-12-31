import unittest
from pathlib import Path

from chax_pl_compiler import FunctionIR, IRInstruction, ModuleIR, compile_module_ir
from chax_pl_module import decode_module
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


class MockCapabilityAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return self.result


def make_add_module():
    return ModuleIR(
        entry_function_id=0,
        functions=(
            FunctionIR(
                function_id=0,
                arg_count=0,
                register_count=3,
                instructions=(
                    IRInstruction("U64_CONST", (0, 20)),
                    IRInstruction("U64_CONST", (1, 22)),
                    IRInstruction("CALL", (2, 1, 0, 2)),
                    IRInstruction("RET", (2,)),
                ),
            ),
            FunctionIR(
                function_id=1,
                arg_count=2,
                register_count=3,
                instructions=(
                    IRInstruction("I64_ADD", (2, 0, 1)),
                    IRInstruction("RET", (2,)),
                ),
            ),
        ),
    )


class ChaXPlModuleTests(unittest.TestCase):
    def test_module_round_trip_is_deterministic(self):
        encoded_a = compile_module_ir(make_add_module())
        encoded_b = compile_module_ir(make_add_module())
        self.assertEqual(encoded_a, encoded_b)
        decoded = decode_module(encoded_a)
        self.assertEqual(0, decoded.entry_function_id)
        self.assertEqual([0, 1], [f.function_id for f in decoded.functions])

    def test_multifunction_call_executes_end_to_end(self):
        encoded = compile_module_ir(make_add_module())
        result = ChaXReferenceVm().execute_module_bytes(encoded)
        self.assertEqual(42, result.return_value)
        self.assertEqual(6, result.steps)

    def test_unknown_function_id_is_rejected(self):
        module = ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 1,
                    (IRInstruction("CALL", (0, 99, 0, 0)), IRInstruction("RET", (0,))),
                ),
            ),
        )
        with self.assertRaisesRegex(ValueError, "unknown function id"):
            compile_module_ir(module)

    def test_call_arg_count_mismatch_is_rejected(self):
        module = ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 2,
                    (IRInstruction("CALL", (0, 1, 0, 1)), IRInstruction("RET", (0,))),
                ),
                FunctionIR(1, 2, 2, (IRInstruction("RET", (0,)),)),
            ),
        )
        with self.assertRaisesRegex(ValueError, "call arg_count mismatch"):
            compile_module_ir(module)

    def test_recursive_call_depth_is_bounded(self):
        module = ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 1,
                    (IRInstruction("CALL", (0, 0, 0, 0)), IRInstruction("RET", (0,))),
                ),
            ),
        )
        encoded = compile_module_ir(module)
        with self.assertRaisesRegex(ChaXVmTrap, "call depth limit exceeded"):
            ChaXReferenceVm(max_call_depth=3, max_steps=100).execute_module_bytes(encoded)

    def test_capability_call_inside_function_uses_same_boundary(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                0,
                value=81,
                confidence=255,
                delta={"bat": "81"},
                namespace=0x01,
                action=0x16,
            )
        )
        module = ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 1,
                    (IRInstruction("CALL", (0, 1, 0, 0)), IRInstruction("RET", (0,))),
                ),
                FunctionIR(
                    1, 0, 1,
                    (
                        IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                        IRInstruction("VERIFY", (0,)),
                        IRInstruction("RET", (0,)),
                    ),
                ),
            ),
        )
        encoded = compile_module_ir(module, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_module_bytes(encoded)
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)
        self.assertEqual(81, result.return_value.value)

    def test_verified_module_cache_hits_after_first_execution(self):
        encoded = compile_module_ir(make_add_module())
        vm = ChaXReferenceVm()
        self.assertEqual(42, vm.execute_module_bytes(encoded).return_value)
        self.assertEqual(42, vm.execute_module_bytes(encoded).return_value)
        stats = vm.cache_stats()
        self.assertEqual(1, stats["module_misses"])
        self.assertEqual(1, stats["module_hits"])
        self.assertEqual(1, stats["module_entries"])

    def test_module_capability_without_registry_is_rejected(self):
        module = ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 1,
                    (IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)), IRInstruction("RET", (0,))),
                ),
            ),
        )
        with self.assertRaisesRegex(ValueError, "capability not allowlisted"):
            compile_module_ir(module)


if __name__ == "__main__":
    unittest.main()
