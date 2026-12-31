import unittest
from pathlib import Path

from chax_pl_hir import (
    VerifiedReadHIR,
    compile_verified_read_hir,
    lower_verified_read_to_package_ir,
)
from chax_pl_package import decode_package
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


class StaticAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return self.result


def ok_result(namespace, action, **delta):
    return CapabilityResult(
        result_code=0,
        confidence=255,
        delta=dict(delta),
        namespace=namespace,
        action=action,
    )


class ChaXPlHigherIrTests(unittest.TestCase):
    def test_action16_u64_lt_lowers_deterministically_and_executes(self):
        node = VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="bat",
            value_kind="u64",
            predicate="u64_lt",
            predicate_value=101,
            failure_trap_code=9001,
        )

        package_a = compile_verified_read_hir(node, registry_path=REGISTRY)
        package_b = compile_verified_read_hir(node, registry_path=REGISTRY)
        self.assertEqual(package_a, package_b)

        decoded = decode_package(
            package_a,
            allowed_capabilities={(0x01, 0x16)},
        )
        names = [
            instruction.opcode
            for instruction in decoded.module.functions[0].program.instructions
        ]
        self.assertEqual(
            [0x30, 0x31, 0x34, 0x01, 0x14, 0x21, 0x33, 0x36, 0x17, 0x01, 0x15, 0x23],
            names,
        )

        adapter = StaticAdapter(ok_result(0x01, 0x16, bat="78"))
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_package_bytes(package_a)
        self.assertEqual(1, result.return_value)
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)

    def test_action17_token_eq_executes(self):
        node = VerifiedReadHIR(
            namespace=0x03,
            action=0x17,
            delta_key="disp",
            value_kind="token",
            predicate="token_eq",
            predicate_value="ON",
            failure_trap_code=9002,
        )
        package = compile_verified_read_hir(node, registry_path=REGISTRY)
        adapter = StaticAdapter(ok_result(0x03, 0x17, disp="ON"))
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_package_bytes(package)
        self.assertEqual(1, result.return_value)

    def test_no_predicate_returns_scalar_token(self):
        node = VerifiedReadHIR(
            namespace=0x03,
            action=0x17,
            delta_key="disp",
            value_kind="token",
            predicate="none",
            failure_trap_code=9003,
        )
        package = compile_verified_read_hir(node, registry_path=REGISTRY)
        adapter = StaticAdapter(ok_result(0x03, 0x17, disp="OFF"))
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_package_bytes(package)
        self.assertEqual("OFF", result.return_value)

    def test_valid_nonzero_result_traps_before_delta_access(self):
        node = VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="bat",
            value_kind="u64",
            predicate="none",
            failure_trap_code=444,
        )
        package = compile_verified_read_hir(node, registry_path=REGISTRY)
        adapter = StaticAdapter(
            CapabilityResult(
                result_code=3,
                confidence=0,
                delta={},
                namespace=0x01,
                action=0x16,
            )
        )
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "explicit trap 444"):
            vm.execute_package_bytes(package)

    def test_side_effect_action_is_rejected_before_lowering(self):
        node = VerifiedReadHIR(
            namespace=0x02,
            action=0x01,
            args=("demo.app",),
            delta_key="x",
            value_kind="token",
        )
        with self.assertRaisesRegex(ValueError, "requires effect=read"):
            compile_verified_read_hir(node, registry_path=REGISTRY)

    def test_unknown_action_is_rejected(self):
        node = VerifiedReadHIR(
            namespace=0x7F,
            action=0x7F,
            delta_key="x",
            value_kind="token",
        )
        with self.assertRaisesRegex(ValueError, "not present in registry"):
            compile_verified_read_hir(node, registry_path=REGISTRY)

    def test_invalid_delta_key_is_rejected(self):
        node = VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="nope",
            value_kind="token",
        )
        with self.assertRaisesRegex(ValueError, "delta_key not declared"):
            compile_verified_read_hir(node, registry_path=REGISTRY)

    def test_unsafe_typed_argument_is_rejected_by_hir(self):
        node = VerifiedReadHIR(
            namespace=0x01,
            action=0x14,
            args=("bad token!",),
            delta_key="adb",
            value_kind="token",
        )
        with self.assertRaisesRegex(ValueError, "must be SAFE_TOKEN"):
            compile_verified_read_hir(node, registry_path=REGISTRY)

    def test_lowered_ir_uses_existing_opcode_vocabulary_only(self):
        node = VerifiedReadHIR(
            namespace=0x03,
            action=0x17,
            delta_key="disp",
            value_kind="token",
            predicate="token_eq",
            predicate_value="ON",
            failure_trap_code=7,
        )
        package_ir = lower_verified_read_to_package_ir(node, registry_path=REGISTRY)
        names = {
            instruction.name
            for function in package_ir.module.functions
            for instruction in function.instructions
        }
        self.assertEqual(
            {
                "CAP_CALL",
                "VERIFY",
                "RESULT_CODE",
                "U64_CONST",
                "I64_EQ",
                "JMP_IF",
                "TRAP",
                "RESULT_DELTA_GET",
                "LOAD_CONST",
                "TOKEN_EQ",
                "RET",
            },
            names,
        )


if __name__ == "__main__":
    unittest.main()
