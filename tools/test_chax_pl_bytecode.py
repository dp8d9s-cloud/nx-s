import unittest

from chax_pl_bytecode import (
    MAGIC,
    Instruction,
    Program,
    decode_program,
    encode_program,
    verify_program,
)


class ChaXPlBytecodeTests(unittest.TestCase):
    def test_minimal_program_round_trip(self):
        program = Program(
            2,
            (
                Instruction(0x01, (0, 7)),
                Instruction(0x23, (0,)),
            ),
        )
        encoded = encode_program(program)
        self.assertEqual(program, decode_program(encoded))
        self.assertLessEqual(len(encoded), 16)

    def test_unknown_opcode_rejected(self):
        malformed = MAGIC + bytes([1, 1, 1, 0xFE, 0])
        with self.assertRaisesRegex(ValueError, "unknown opcode"):
            decode_program(malformed)

    def test_invalid_branch_rejected(self):
        program = Program(1, (Instruction(0x20, (3,)),))
        with self.assertRaisesRegex(ValueError, "branch target out of range"):
            verify_program(program)

    def test_non_allowlisted_capability_rejected(self):
        program = Program(
            1,
            (Instruction(0x30, (0, 0x01, 0x16, 0, 0)),),
        )
        with self.assertRaisesRegex(ValueError, "capability not allowlisted"):
            verify_program(program, frozenset({(0x01, 0x14)}))

    def test_allowlisted_capability_validates(self):
        program = Program(
            1,
            (
                Instruction(0x30, (0, 0x01, 0x16, 0, 0)),
                Instruction(0x31, (0,)),
                Instruction(0x23, (0,)),
            ),
        )
        verify_program(program, frozenset({(0x01, 0x16)}))
        encoded = encode_program(program, {(0x01, 0x16)})
        self.assertEqual(
            program,
            decode_program(encoded, {(0x01, 0x16)}),
        )


if __name__ == "__main__":
    unittest.main()
