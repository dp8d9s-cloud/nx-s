import unittest

from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap
from nx import with_checksum
from nxstack import compile_nxs


def run(text):
    return ChaXReferenceVm().execute_bytes(compile_nxs(text)).return_value


class NxDataTests(unittest.TestCase):
    def test_list_build_and_index(self):
        # lst; push 10,20,30 via psh; get index 1 -> 20
        text = with_checksum("s1 lst 10 psh 20 psh 30 psh 1 get ret")
        self.assertEqual(20, run(text))

    def test_list_len(self):
        text = with_checksum("s1 lst 7 psh 8 psh 9 psh len ret")
        self.assertEqual(3, run(text))

    def test_list_sum_loop(self):
        # build [5,4,3,2,1] then sum with loop over indexes
        # r0=list, r1=i, r2=total
        # items: 0:lst 1:>0 2:<0 3:5 4:psh 5:<0 6:4 7:psh 8:<0 9:3 10:psh
        # 11:<0 12:2 13:psh 14:<0 15:1 16:psh 17:0 18:>1 19:0 20:>2
        # loop head 21:<0 22:len 23:<1 24:lt 25:?27 26:j38
        # body 27:<2 28:<0 29:<1 30:get 31:+ 32:>2 33:<1 34:1 35:+ 36:>1 37:j21
        # 38:<2 39:ret
        text = with_checksum(
            "s1 lst >0 <0 5 psh <0 4 psh <0 3 psh <0 2 psh <0 1 psh "
            "0 >1 0 >2 <1 <0 len lt ?27 j38 <2 <0 <1 get + >2 <1 1 + >1 j21 <2 ret")
        self.assertEqual(15, run(text))

    def test_map_int_keys(self):
        # map[7]=42; map[7] -> 42
        text = with_checksum("s1 map 7 42 set 7 mget ret")
        self.assertEqual(42, run(text))

    def test_map_has(self):
        text = with_checksum("s1 map 7 42 set 9 has ret")
        self.assertEqual(0, run(text))
        text2 = with_checksum("s1 map 7 42 set 7 has ret")
        self.assertEqual(1, run(text2))

    def test_list_oob_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run(with_checksum("s1 lst 5 get ret"))

    def test_map_missing_key_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run(with_checksum("s1 map 3 mget ret"))

    def test_type_confusion_traps(self):
        with self.assertRaises(ChaXVmTrap):
            run(with_checksum("s1 5 1 get ret"))


if __name__ == "__main__":
    unittest.main()
