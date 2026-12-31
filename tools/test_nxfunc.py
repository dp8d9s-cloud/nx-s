import unittest

from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from nx import with_checksum
from nxstack import compile_nxs_module, compile_nxs_package

FACT = "s1 5 cl1.1 ret fn1.1 dup 2 lt ?10 dup 1 - cl1.1 * j10 >2 <2 ret"
HELPERS = "s1 3 4 cl1.2 cl2.1 ret fn1.2 + ret fn2.1 dup + ret"
BOMB = "s1 cl1.0 ret fn1.0 cl1.0 ret"


def run_module(source: str):
    vm = ChaXReferenceVm()
    return vm.execute_module_bytes(
        compile_nxs_module(with_checksum(source))).return_value


class NxFuncTests(unittest.TestCase):
    def test_recursion_factorial(self):
        self.assertEqual(120, run_module(FACT))

    def test_helper_chain(self):
        self.assertEqual(14, run_module(HELPERS))

    def test_call_depth_limit_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run_module(BOMB)

    def test_functions_in_package_with_literals(self):
        # fn1 wraps a value in <b>..</b> using string literals (package mode)
        source = (
            's1 "x" cl1.1 ret fn1.1 "<b>" swp cat "</b>" cat ret'
        )
        vm = ChaXReferenceVm()
        result = vm.execute_package_bytes(
            compile_nxs_package(with_checksum(source))).return_value
        self.assertEqual("<b>x</b>", str(result))


if __name__ == "__main__":
    unittest.main()
