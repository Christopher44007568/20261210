import unittest

from mqtt5_publish import PublishStreamParser
from mqtt5_publish.errors import MqttProtocolError, TopicAliasInvalidError

from tests.support import build_publish, fragment_bytes


class TopicAliasTests(unittest.TestCase):
    def test_bind_then_empty_topic_uses_current_binding(self):
        first = build_publish("sensor/temp", b"21", topic_alias=1)
        second = build_publish("", b"22", topic_alias=1)
        parser = PublishStreamParser()
        messages = parser.parse_all(first + second)
        self.assertEqual([m.topic for m in messages], ["sensor/temp", "sensor/temp"])
        self.assertEqual([m.wire_topic for m in messages], ["sensor/temp", ""])
        self.assertEqual([m.topic_alias for m in messages], [1, 1])
        self.assertEqual(parser.alias_bindings, {1: "sensor/temp"})

    def test_alias_rebinding_uses_latest_topic(self):
        stream = b"".join([
            build_publish("topic-a", b"1", topic_alias=7),
            build_publish("", b"2", topic_alias=7),
            build_publish("topic-b", b"3", topic_alias=7),
            build_publish("", b"4", topic_alias=7),
        ])
        parser = PublishStreamParser()
        messages = parser.parse_all(stream)
        self.assertEqual([m.topic for m in messages],
                         ["topic-a", "topic-a", "topic-b", "topic-b"])
        self.assertEqual(parser.alias_bindings[7], "topic-b")

    def test_multiple_aliases_are_independent_and_ordered(self):
        stream = b"".join([
            build_publish("a", b"1", topic_alias=1),
            build_publish("b", b"2", topic_alias=2),
            build_publish("", b"3", topic_alias=1),
            build_publish("", b"4", topic_alias=2),
        ])
        parser = PublishStreamParser()
        messages = parser.parse_all(stream)
        self.assertEqual([m.topic for m in messages], ["a", "b", "a", "b"])
        self.assertEqual(parser.alias_bindings, {1: "a", 2: "b"})

    def test_invalid_alias_errors_match_between_full_and_fragmented(self):
        cases = [
            build_publish("x", b"", topic_alias=0),
            build_publish("", b"", topic_alias=9),
            build_publish("", b"", topic_alias=2),
        ]
        for index, packet in enumerate(cases):
            with self.subTest(index=index):
                full_parser = PublishStreamParser(topic_alias_maximum=2)
                with self.assertRaises(MqttProtocolError) as full_cm:
                    full_parser.parse_all(packet)

                chunk_parser = PublishStreamParser(topic_alias_maximum=2)
                with self.assertRaises(MqttProtocolError) as chunk_cm:
                    for chunk in fragment_bytes(packet, 1):
                        chunk_parser.feed(chunk)
                    chunk_parser.eof()

                self.assertEqual(full_cm.exception.offset, chunk_cm.exception.offset)
                self.assertEqual(full_cm.exception.reason_code, chunk_cm.exception.reason_code)
                if index == 1:
                    self.assertIsInstance(full_cm.exception, TopicAliasInvalidError)
                    self.assertEqual(full_cm.exception.reason_code, 0x94)
                elif index == 2:
                    self.assertEqual(full_cm.exception.reason_code, 0x82)

    def test_reset_clears_connection_bindings(self):
        parser = PublishStreamParser()
        parser.parse_all(build_publish("a", topic_alias=1))
        self.assertEqual(parser.alias_bindings, {1: "a"})
        parser.reset_connection()
        self.assertEqual(parser.alias_bindings, {})
        with self.assertRaises(MqttProtocolError):
            parser.parse_all(build_publish("", topic_alias=1))


if __name__ == "__main__":
    unittest.main()
