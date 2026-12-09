import random
import unittest

from mqtt5_publish import PublishStreamParser, PublishSubscriber, parse_publish_stream

from tests.support import build_publish, fragment_bytes


class FragmentEquivalenceTests(unittest.TestCase):
    def setUp(self):
        self.packets = [
            build_publish("sensor/temp", b"21.5", qos=0, retain=True),
            build_publish("sensor/humidity", b"48%", qos=1, packet_identifier=10),
            build_publish("device/001/state", b'{"online":true}', qos=2,
                          packet_identifier=20, dup=True),
            build_publish("a/b/c", b"", qos=0),
            build_publish("iot/telemetry", bytes(range(256)) * 4, qos=1,
                          packet_identifier=65535),
        ]
        self.stream = b"".join(self.packets)
        self.expected = parse_publish_stream(self.stream)

    def test_one_shot_message_fields(self):
        self.assertEqual(len(self.expected), 5)
        self.assertEqual([m.topic for m in self.expected], [
            "sensor/temp", "sensor/humidity", "device/001/state", "a/b/c", "iot/telemetry"
        ])
        self.assertEqual(self.expected[0].payload, b"21.5")
        self.assertTrue(self.expected[0].retain)
        self.assertEqual(self.expected[1].packet_identifier, 10)
        self.assertEqual(self.expected[2].qos, 2)
        self.assertTrue(self.expected[2].dup)
        self.assertEqual(self.expected[3].payload, b"")
        self.assertEqual(self.expected[4].payload, bytes(range(256)) * 4)

    def test_many_fragment_patterns_match_complete_input(self):
        patterns = [1, 2, 3, 7, 13, 64, 127, [1, 1000], [3, 17, 4096], [2, 5, 1, 97]]
        for pattern in patterns:
            with self.subTest(pattern=pattern):
                parser = PublishStreamParser()
                messages = parser.feed_chunks(fragment_bytes(self.stream, pattern))
                parser.eof()
                self.assertEqual(messages, self.expected)
                self.assertEqual(parser.sequence, len(self.expected))

    def test_random_chunks_match_complete_input(self):
        rng = random.Random(424242)
        for trial in range(40):
            parser = PublishStreamParser()
            messages = []
            position = 0
            while position < len(self.stream):
                size = rng.choice([1, 2, 3, 5, 8, 13, 31, 128, 512, rng.randrange(1, 200)])
                messages.extend(parser.feed(self.stream[position:position + size]))
                position += size
            parser.eof()
            self.assertEqual(messages, self.expected, msg=f"trial {trial}")

    def test_subscriber_receives_only_complete_packets_once(self):
        received = []
        subscriber = PublishSubscriber(handler=received.append)
        chunks = fragment_bytes(self.stream, [1, 4, 17, 64])
        for chunk in chunks:
            subscriber.feed(chunk)
        subscriber.eof()
        self.assertEqual(subscriber.delivery_count, len(self.expected))
        self.assertEqual([message.payload for message in received],
                         [message.payload for message in self.expected])
        self.assertEqual(received, self.expected)

    def test_half_packet_is_never_delivered(self):
        packet = self.packets[1]
        standalone_expected = parse_publish_stream(packet)[0]
        cut = len(packet) // 2
        subscriber = PublishSubscriber()
        completed = subscriber.feed(packet[:cut])
        self.assertEqual(completed, [])
        self.assertEqual(subscriber.messages, [])
        self.assertGreater(subscriber.parser.buffered_bytes, 0)

        completed = subscriber.feed(packet[cut:])
        subscriber.eof()
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0], standalone_expected)
        self.assertEqual(subscriber.delivery_count, 1)


if __name__ == "__main__":
    unittest.main()
