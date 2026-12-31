import unittest
from pathlib import Path

from chax_pl_capabilities import load_capability_bindings
from chax_pl_compiler import IRInstruction, ProgramIR, compile_program_ir


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


class ChaXPlCompilerTests(unittest.TestCase):
    def test_registry_bindings_are_generated_from_v3_source(self):
        bindings = load_capability_bindings(REGISTRY)
        required = {(0x02, 0x01), (0x01, 0x14), (0x03, 0x15), (0x01, 0x16)}
        self.assertTrue(required.issubset(set(bindings)))
        self.assertEqual("DEVICE_BASIC_STATE_READ", bindings[(0x01, 0x16)].name)

    def test_canonical_program_compiles_to_exact_cxb(self):
        program = ProgramIR(
            2,
            (
                IRInstruction("U64_CONST", (0, 7)),
                IRInstruction("RET", (0,)),
            ),
        )
        encoded = compile_program_ir(program)
        self.assertEqual("4358423101020201020007230100", encoded.hex())

    def test_capability_program_compiles_using_registry_authority(self):
        program = ProgramIR(
            1,
            (
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),
                IRInstruction("VERIFY", (0,)),
                IRInstruction("RET", (0,)),
            ),
        )
        encoded = compile_program_ir(program, registry_path=REGISTRY)
        self.assertEqual("4358423101010330050001160000310100230100", encoded.hex())

    def test_capability_without_registry_is_rejected(self):
        program = ProgramIR(
            1,
            (IRInstruction("CAP_CALL", (0, 0x01, 0x16, 0, 0)),),
        )
        with self.assertRaisesRegex(ValueError, "capability not allowlisted"):
            compile_program_ir(program)

    def test_registry_binding_exposes_action_arity(self):
        bindings = load_capability_bindings(REGISTRY)
        self.assertEqual((1, 1), (bindings[(0x01, 0x14)].min_args, bindings[(0x01, 0x14)].max_args))
        self.assertEqual((0, 0), (bindings[(0x01, 0x16)].min_args, bindings[(0x01, 0x16)].max_args))

    def test_action16_extra_arg_is_rejected_from_registry_contract(self):
        program = ProgramIR(
            2,
            (
                IRInstruction("U64_CONST", (1, 7)),
                IRInstruction("CAP_CALL", (0, 0x01, 0x16, 1, 1)),
            ),
        )
        with self.assertRaisesRegex(ValueError, "argc 1 does not match 0"):
            compile_program_ir(program, registry_path=REGISTRY)

    def test_action14_requires_one_arg_but_valid_arity_compiles(self):
        bad = ProgramIR(1, (IRInstruction("CAP_CALL", (0, 0x01, 0x14, 0, 0)),))
        with self.assertRaisesRegex(ValueError, "argc 0 does not match 1"):
            compile_program_ir(bad, registry_path=REGISTRY)

        good = ProgramIR(
            2,
            (
                IRInstruction("U64_CONST", (1, 0)),
                IRInstruction("CAP_CALL", (0, 0x01, 0x14, 1, 1)),
            ),
        )
        encoded = compile_program_ir(good, registry_path=REGISTRY)
        self.assertTrue(encoded.startswith(b"CXB1"))

    def test_unknown_ir_instruction_rejected(self):
        program = ProgramIR(1, (IRInstruction("RAW_SHELL", (0,)),))
        with self.assertRaisesRegex(ValueError, "unknown IR instruction"):
            compile_program_ir(program, registry_path=REGISTRY)


if __name__ == "__main__":
    unittest.main()
