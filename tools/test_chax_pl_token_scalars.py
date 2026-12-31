import unittest

from chax_pl_compiler import (
    ConstantIR,
    FunctionIR,
    IRInstruction,
    ModuleIR,
    PackageIR,
    compile_package_ir,
)
from chax_pl_data import TYPE_UTF8
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap


def compile_token_program(instructions, constants, register_count):
    return compile_package_ir(
        PackageIR(
            module=ModuleIR(
                0,
                (
                    FunctionIR(
                        0,
                        0,
                        register_count,
                        tuple(instructions),
                    ),
                ),
            ),
            constants=tuple(constants),
        )
    )


class ChaXPlTokenScalarTests(unittest.TestCase):
    def test_token_eq_true_and_false(self):
        true_program = compile_token_program(
            (
                IRInstruction("LOAD_CONST", (0, 1)),
                IRInstruction("LOAD_CONST", (1, 2)),
                IRInstruction("TOKEN_EQ", (2, 0, 1)),
                IRInstruction("RET", (2,)),
            ),
            (
                ConstantIR(1, TYPE_UTF8, "ON"),
                ConstantIR(2, TYPE_UTF8, "ON"),
            ),
            3,
        )
        false_program = compile_token_program(
            (
                IRInstruction("LOAD_CONST", (0, 1)),
                IRInstruction("LOAD_CONST", (1, 2)),
                IRInstruction("TOKEN_EQ", (2, 0, 1)),
                IRInstruction("RET", (2,)),
            ),
            (
                ConstantIR(1, TYPE_UTF8, "ON"),
                ConstantIR(2, TYPE_UTF8, "OFF"),
            ),
            3,
        )
        self.assertEqual(1, ChaXReferenceVm().execute_package_bytes(true_program).return_value)
        self.assertEqual(0, ChaXReferenceVm().execute_package_bytes(false_program).return_value)

    def test_token_eq_rejects_unsafe_string(self):
        program = compile_token_program(
            (
                IRInstruction("LOAD_CONST", (0, 1)),
                IRInstruction("LOAD_CONST", (1, 2)),
                IRInstruction("TOKEN_EQ", (2, 0, 1)),
                IRInstruction("RET", (2,)),
            ),
            (
                ConstantIR(1, TYPE_UTF8, "ON"),
                ConstantIR(2, TYPE_UTF8, "bad token!"),
            ),
            3,
        )
        with self.assertRaisesRegex(ChaXVmTrap, "TOKEN_EQ rhs must be SAFE_TOKEN"):
            ChaXReferenceVm().execute_package_bytes(program)

    def test_token_to_u64_success(self):
        program = compile_token_program(
            (
                IRInstruction("LOAD_CONST", (0, 1)),
                IRInstruction("TOKEN_TO_U64", (1, 0)),
                IRInstruction("RET", (1,)),
            ),
            (ConstantIR(1, TYPE_UTF8, "79"),),
            2,
        )
        self.assertEqual(79, ChaXReferenceVm().execute_package_bytes(program).return_value)

    def test_token_to_u64_rejects_noncanonical_and_overflow(self):
        for token, message in (
            ("00", "canonical decimal token"),
            ("12a", "canonical decimal token"),
            ("18446744073709551616", "out of range"),
        ):
            program = compile_token_program(
                (
                    IRInstruction("LOAD_CONST", (0, 1)),
                    IRInstruction("TOKEN_TO_U64", (1, 0)),
                    IRInstruction("RET", (1,)),
                ),
                (ConstantIR(1, TYPE_UTF8, token),),
                2,
            )
            with self.subTest(token=token):
                with self.assertRaisesRegex(ChaXVmTrap, message):
                    ChaXReferenceVm().execute_package_bytes(program)


if __name__ == "__main__":
    unittest.main()
