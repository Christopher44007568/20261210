import sys
import unittest

from mqtt5_publish import PublishStreamParser
from mqtt5_publish.errors import MqttParseError

from tests.support import build_publish, fragment_bytes


class ErrorOffsetAndMemoryTests(unittest.TestCase):
    def test_chunked_and_full_error_offsets_match(self):
        invalid_utf8_topic = build_publish(b"\xff", b"x")
        for packet in [
            invalid_utf8_topic,
            bytes.fromhex("30ffffffff7f00"),
            build_publish("topic", b"x", remaining_length_override=999),
        ]:
            with self.subTest(packet=packet.hex()):
                full = PublishStreamParser()
                with self.assertRaises(MqttParseError) as full_cm:
                    full.parse_all(packet)

                chunked = PublishStreamParser()
                with self.assertRaises(MqttParseError) as chunk_cm:
                    for chunk in fragment_bytes(packet, [1, 3, 7]):
                        chunked.feed(chunk)
                    chunked.eof()
                self.assertEqual(full_cm.exception.offset, chunk_cm.exception.offset)
                self.assertEqual(full_cm.exception.field, chunk_cm.exception.field)

    def test_max_declared_remaining_length_does_not_allocate(self):
        parser = PublishStreamParser()
        parser.feed(bytes.fromhex("30ffffff7f"))
        self.assertEqual(parser.sequence, 0)
        self.assertEqual(parser.buffered_bytes, 5)
        self.assertLessEqual(sys.getsizeof(parser._buffer), 64)
        with self.assertRaises(MqttParseError) as cm:
            parser.eof()
        self.assertEqual(cm.exception.offset, 5)

    def test_truncated_packet_reports_end_offset_in_all_modes(self):
        packet = build_publish("topic", b"payload")
        truncated = packet[:-3]
        full = PublishStreamParser()
        with self.assertRaises(MqttParseError) as full_cm:
            full.parse_all(truncated)

        chunked = PublishStreamParser()
        for chunk in fragment_bytes(truncated, 2):
            chunked.feed(chunk)
        with self.assertRaises(MqttParseError) as chunk_cm:
            chunked.eof()
        self.assertEqual(full_cm.exception.offset, len(truncated))
        self.assertEqual(chunk_cm.exception.offset, len(truncated))

    def test_failed_parser_is_sticky(self):
        parser = PublishStreamParser()
        with self.assertRaises(MqttParseError):
            parser.feed(bytes([0x40]))
        with self.assertRaises(MqttParseError):
            parser.feed(b"")


if __name__ == "__main__":
    unittest.main()
