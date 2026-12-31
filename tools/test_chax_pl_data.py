import unittest

from chax_pl_data import (
    Constant, ConstantPool, TYPE_BOOL, TYPE_BYTES, TYPE_I64, TYPE_U64, TYPE_UTF8,
    decode_constant_pool, encode_constant_pool,
)


class ChaXPlDataTests(unittest.TestCase):
    def test_all_v1_constant_types_round_trip_deterministically(self):
        pool = ConstantPool((
            Constant(4, TYPE_UTF8, "CHA-X"),
            Constant(0, TYPE_U64, 123),
            Constant(3, TYPE_BOOL, True),
            Constant(2, TYPE_I64, -7),
            Constant(5, TYPE_BYTES, b"\x00\xFF"),
        ))
        encoded_a = encode_constant_pool(pool)
        encoded_b = encode_constant_pool(pool)
        self.assertEqual(encoded_a, encoded_b)
        decoded = decode_constant_pool(encoded_a)
        self.assertEqual([0, 2, 3, 4, 5], [c.constant_id for c in decoded.constants])
        values = decoded.as_dict()
        self.assertEqual(123, values[0])
        self.assertEqual(-7, values[2])
        self.assertIs(True, values[3])
        self.assertEqual("CHA-X", values[4])
        self.assertEqual(b"\x00\xFF", values[5])

    def test_duplicate_constant_id_is_rejected(self):
        pool = ConstantPool((Constant(1, TYPE_U64, 1), Constant(1, TYPE_U64, 2)))
        with self.assertRaisesRegex(ValueError, "duplicate constant id"):
            encode_constant_pool(pool)

    def test_invalid_bool_value_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid BOOL constant"):
            encode_constant_pool(ConstantPool((Constant(1, TYPE_BOOL, 1),)))

    def test_out_of_range_u64_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid U64 constant"):
            encode_constant_pool(ConstantPool((Constant(1, TYPE_U64, 1 << 64),)))

    def test_invalid_utf8_payload_is_rejected(self):
        malformed = b"CXD1" + bytes([1, 1, 0, TYPE_UTF8, 1, 0xFF])
        with self.assertRaisesRegex(ValueError, "invalid UTF8 payload"):
            decode_constant_pool(malformed)


if __name__ == "__main__":
    unittest.main()
