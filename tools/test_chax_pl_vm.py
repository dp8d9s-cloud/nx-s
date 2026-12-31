import unittest
from pathlib import Path

from chax_pl_bytecode import Instruction, Program, encode_program
from chax_pl_compiler import IRInstruction, ProgramIR, compile_program_ir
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


class ChaXPlVmTests(unittest.TestCase):
    def test_arithmetic_end_to_end(self):
        program = ProgramIR(
            4,
            (
                IRInstruction("U64_CONST", (0, 7)),
                IRInstruction("U64_CONST", (1, 5)),
                IRInstruction("I64_ADD", (2, 0, 1)),
                IRInstruction("U64_CONST", (3, 3)),
                IRInstruction("I64_MUL", (2, 2, 3)),
                IRInstruction("RET", (2,)),
            ),
        )
        result = ChaXReferenceVm().execute_bytes(compile_program_ir(program))
        self.assertEqual(36, result.return_value)
        self.assertEqual(6, result.steps)

    def test_conditional_branch_end_to_end(self):
        program = ProgramIR(
            4,
            (
                IRInstruction("U64_CONST", (0, 2)),
                IRInstruction("U64_CONST", (1, 3)),
                IRInstruction("I64_LT", (2, 0, 1)),
                IRInstruction("JMP_IF", (2, 6)),
                IRInstruction("U64_CONST", (3, 99)),
                IRInstruction("RET", (3,)),
                IRInstruction("U64_CONST", (3, 42)),
                IRInstruction("RET", (3,)),
            ),
        )
        result = ChaXReferenceVm().execute_bytes(compile_program_ir(program))
        self.assertEqual(42, result.return_value)

    def test_step_limit_stops_infinite_loop(self):
        program = ProgramIR(1, (IRInstruction("JMP", (0,)),))
        bytecode = compile_program_ir(program)
        with self.assertRaisesRegex(ChaXVmTrap, "step limit exceeded"):
            ChaXReferenceVm(max_steps=5).execute_bytes(bytecode)

    def test_division_by_zero_traps(self):
        program = ProgramIR(
            3,
            (
                IRInstruction("U64_CONST", (0, 10)),
                IRInstruction("U64_CONST", (1, 0)),
                IRInstruction("I64_DIV", (2, 0, 1)),
                IRInstruction("RET", (2,)),
            ),
        )
        with self.assertRaisesRegex(ChaXVmTrap, "division by zero"):
            ChaXReferenceVm().execute_bytes(compile_program_ir(program))

    def test_action16_through_typed_mock_adapter(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                0,
                value=77,
                confidence=255,
                delta={"bat": "77"},
                namespace=0x01,
                action=0x16,
            )
        )
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("VERIFY", (0,)),
                IRInstruction("RET", (0,)),
            ),
        )
        bytecode = compile_program_ir(program, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_bytes(bytecode)
        self.assertEqual([(0x01, 0x16, ())], adapter.calls)
        self.assertIsInstance(result.return_value, CapabilityResult)
        self.assertTrue(result.return_value.ok)
        self.assertEqual(77, result.return_value.value)

    def test_vm_rejects_wrong_capability_arity_before_adapter_dispatch(self):
        adapter = MockCapabilityAdapter(CapabilityResult(0, value=77, confidence=255))
        program = Program(
            2,
            (
                Instruction(0x01, (1, 7)),
                Instruction(0x30, (0, 0x01, 0x16, 1, 1)),
                Instruction(0x23, (0,)),
            ),
        )
        bytecode = encode_program(program, {(0x01, 0x16)})
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "argc 1 does not match 0"):
            vm.execute_bytes(bytecode)
        self.assertEqual([], adapter.calls)

    def test_contract_valid_failure_result_passes_verify(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                1,
                error="mock failure",
                confidence=0,
                delta={},
                namespace=0x01,
                action=0x16,
            )
        )
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("VERIFY", (0,)),
                IRInstruction("RET", (0,)),
            ),
        )
        bytecode = compile_program_ir(program, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        result = vm.execute_bytes(bytecode)
        self.assertEqual(1, result.return_value.result_code)
        self.assertFalse(result.return_value.ok)

    def test_verify_rejects_confidence_mismatch(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                0,
                confidence=0,
                delta={"bat": "77"},
                namespace=0x01,
                action=0x16,
            )
        )
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("VERIFY", (0,)),
                IRInstruction("RET", (0,)),
            ),
        )
        bytecode = compile_program_ir(program, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "confidence mismatch"):
            vm.execute_bytes(bytecode)

    def test_verify_rejects_required_delta_missing(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                0,
                confidence=255,
                delta={},
                namespace=0x01,
                action=0x16,
            )
        )
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("VERIFY", (0,)),
                IRInstruction("RET", (0,)),
            ),
        )
        bytecode = compile_program_ir(program, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "required delta key missing"):
            vm.execute_bytes(bytecode)

    def test_verify_rejects_forbidden_delta_on_failure(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                1,
                confidence=0,
                delta={"bat": "77"},
                namespace=0x01,
                action=0x16,
            )
        )
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("VERIFY", (0,)),
                IRInstruction("RET", (0,)),
            ),
        )
        bytecode = compile_program_ir(program, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "forbidden delta key present"):
            vm.execute_bytes(bytecode)

    def test_capability_adapter_result_identity_mismatch_is_rejected(self):
        adapter = MockCapabilityAdapter(
            CapabilityResult(
                0,
                confidence=255,
                delta={"bat": "77"},
                namespace=0x03,
                action=0x17,
            )
        )
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("RET", (0,)),
            ),
        )
        bytecode = compile_program_ir(program, registry_path=REGISTRY)
        vm = ChaXReferenceVm.from_registry(REGISTRY, capability_adapter=adapter)
        with self.assertRaisesRegex(ChaXVmTrap, "capability adapter result identity mismatch"):
            vm.execute_bytes(bytecode)

    def test_verified_program_cache_hits_after_first_execution(self):
        program = ProgramIR(
            1,
            (IRInstruction("U64_CONST", (0, 5)), IRInstruction("RET", (0,))),
        )
        bytecode = compile_program_ir(program)
        vm = ChaXReferenceVm()
        self.assertEqual(5, vm.execute_bytes(bytecode).return_value)
        self.assertEqual(5, vm.execute_bytes(bytecode).return_value)
        stats = vm.cache_stats()
        self.assertEqual(1, stats["program_misses"])
        self.assertEqual(1, stats["program_hits"])
        self.assertEqual(1, stats["program_entries"])

    def test_bytecode_size_limit_is_fail_closed(self):
        program = ProgramIR(
            1,
            (IRInstruction("U64_CONST", (0, 5)), IRInstruction("RET", (0,))),
        )
        bytecode = compile_program_ir(program)
        vm = ChaXReferenceVm(max_bytecode_bytes=len(bytecode) - 1)
        with self.assertRaisesRegex(ChaXVmTrap, "bytecode size limit exceeded"):
            vm.execute_bytes(bytecode)

    def test_checkpoint_sink_receives_id(self):
        checkpoints = []
        program = ProgramIR(
            1,
            (
                IRInstruction("CHECKPOINT", (123,)),
                IRInstruction("U64_CONST", (0, 9)),
                IRInstruction("RET", (0,)),
            ),
        )
        result = ChaXReferenceVm(checkpoint_sink=checkpoints.append).execute_bytes(
            compile_program_ir(program)
        )
        self.assertEqual([123], checkpoints)
        self.assertEqual(9, result.return_value)


if __name__ == "__main__":
    unittest.main()
