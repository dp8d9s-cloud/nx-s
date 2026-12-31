import unittest

from chax_pl_compiler import (
    ConstantIR, FunctionIR, IRInstruction, ModuleIR, PackageIR, compile_package_ir,
)
from chax_pl_data import TYPE_BOOL, TYPE_BYTES, TYPE_UTF8
from chax_pl_package import decode_package
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap


def make_package_ir(constant_id=7, value="hello", type_code=TYPE_UTF8):
    return PackageIR(
        module=ModuleIR(
            entry_function_id=0,
            functions=(
                FunctionIR(
                    function_id=0, arg_count=0, register_count=1,
                    instructions=(
                        IRInstruction("LOAD_CONST", (0, constant_id)),
                        IRInstruction("RET", (0,)),
                    ),
                ),
            ),
        ),
        constants=(ConstantIR(constant_id, type_code, value),),
    )


class ChaXPlPackageTests(unittest.TestCase):
    def test_utf8_constant_executes_end_to_end(self):
        encoded = compile_package_ir(make_package_ir())
        result = ChaXReferenceVm().execute_package_bytes(encoded)
        self.assertEqual("hello", result.return_value)

    def test_bytes_constant_executes_end_to_end(self):
        encoded = compile_package_ir(make_package_ir(8, b"abc\x00", TYPE_BYTES))
        result = ChaXReferenceVm().execute_package_bytes(encoded)
        self.assertEqual(b"abc\x00", result.return_value)

    def test_bool_constant_executes_end_to_end(self):
        encoded = compile_package_ir(make_package_ir(9, True, TYPE_BOOL))
        result = ChaXReferenceVm().execute_package_bytes(encoded)
        self.assertIs(True, result.return_value)

    def test_missing_constant_is_rejected_before_execution(self):
        package = PackageIR(
            module=ModuleIR(
                0,
                (FunctionIR(0, 0, 1, (IRInstruction("LOAD_CONST", (0, 99)), IRInstruction("RET", (0,)))),),
            ),
            constants=(),
        )
        with self.assertRaisesRegex(ValueError, "unknown constant id"):
            compile_package_ir(package)

    def test_load_const_without_package_traps(self):
        module = ModuleIR(
            0,
            (FunctionIR(0, 0, 1, (IRInstruction("LOAD_CONST", (0, 7)), IRInstruction("RET", (0,)))),),
        )
        from chax_pl_compiler import compile_module_ir
        encoded = compile_module_ir(module)
        with self.assertRaisesRegex(ChaXVmTrap, "LOAD_CONST requires a CXP1 package"):
            ChaXReferenceVm().execute_module_bytes(encoded)

    def test_package_round_trip_and_cache(self):
        encoded = compile_package_ir(make_package_ir())
        decoded = decode_package(encoded)
        self.assertEqual("hello", decoded.constants.as_dict()[7])
        vm = ChaXReferenceVm()
        self.assertEqual("hello", vm.execute_package_bytes(encoded).return_value)
        self.assertEqual("hello", vm.execute_package_bytes(encoded).return_value)
        stats = vm.cache_stats()
        self.assertEqual(1, stats["package_misses"])
        self.assertEqual(1, stats["package_hits"])
        self.assertEqual(1, stats["package_entries"])


if __name__ == "__main__":
    unittest.main()
