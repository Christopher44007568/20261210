import unittest

from mqtt5_publish import MAX_VBI, decode_vbi, encode_vbi
from mqtt5_publish.errors import MqttParseError


class VbiTests(unittest.TestCase):
    def test_round_trip_boundaries(self):
        for value in [0, 1, 127, 128, 16383, 16384, 2_097_151, 2_097_152, MAX_VBI]:
            encoded = encode_vbi(value)
            decoded = decode_vbi(encoded, 0, len(encoded))
            self.assertIsNotNone(decoded)
            self.assertEqual(decoded.value, value)
            self.assertEqual(decoded.size, len(encoded))

    def test_incomplete_continuation_waits(self):
        self.assertIsNone(decode_vbi(b"\x80", 0, 1))
        self.assertIsNone(decode_vbi(b"\x80\x80", 0, 2))

    def test_five_byte_and_non_canonical_rejected(self):
        with self.assertRaises(MqttParseError):
            decode_vbi(bytes.fromhex("ffffffff7f"), 0, 5)
        with self.assertRaises(MqttParseError):
            decode_vbi(b"\x80\x00", 0, 2)


if __name__ == "__main__":
    unittest.main()
