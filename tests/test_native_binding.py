import random
import unittest

from mqtt5_publish import PublishStreamParser, native_available
from mqtt5_publish.native_binding import NativePublishParser

from tests.support import build_publish


@unittest.skipUnless(native_available(), "compiled native core is unavailable")
class NativeBindingTests(unittest.TestCase):
    def test_native_matches_pure_parser_on_random_stream(self):
        rng = random.Random(987654)
        packets = []
        aliases = {}
        topics = ["a", "sensor/temp", "device/001/state", "long/topic/name/value"]
        for index in range(120):
            topic = rng.choice(topics)
            alias = rng.randrange(1, 9) if index % 3 == 0 else None
            if alias is not None:
                if index % 2 == 0 or alias not in aliases:
                    aliases[alias] = topic
                else:
                    topic = ""
            properties = b"".join([
                bytes([1, rng.choice([0, 1])]),
                bytes([2]) + rng.randrange(1_000_000).to_bytes(4, "big"),
                bytes([3]) + len(b"application/json").to_bytes(2, "big") + b"application/json",
                bytes([38]) + len(b"k").to_bytes(2, "big") + b"k" +
                len(f"v{index}".encode()).to_bytes(2, "big") + f"v{index}".encode(),
            ])
            payload = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 120)))
            packets.append(build_publish(
                topic, payload, qos=rng.choice([0, 1, 2]),
                packet_identifier=rng.randrange(1, 65535),
                retain=bool(index % 4 == 0), dup=bool(index % 9 == 0),
                topic_alias=alias, properties=properties,
            ))
        stream = b"".join(packets)
        expected = PublishStreamParser(topic_alias_maximum=8).parse_all(stream)
        native = NativePublishParser(topic_alias_maximum=8).parse_all(stream)
        self.assertEqual(native, expected)

    def test_native_fragmentation_and_memory_limit(self):
        stream = b"".join(
            build_publish(f"topic/{i % 16}", f"payload-{i}".encode(),
                          qos=1, packet_identifier=i + 1, topic_alias=i % 16 + 1,
                          properties=bytes([1, 1, 3]) +
                          len(b"application/json").to_bytes(2, "big") + b"application/json")
            for i in range(200)
        )
        parser = NativePublishParser(topic_alias_maximum=16)
        messages = []
        for start in range(0, len(stream), 4096):
            messages.extend(parser.feed(stream[start:start + 4096]))
        parser.eof()
        self.assertEqual(len(messages), 200)
        self.assertEqual([m.topic for m in messages[:3]],
                         ["topic/0", "topic/1", "topic/2"])
        self.assertLess(parser.memory_used(), 96 * 1024)

    def test_native_error_offset_parity(self):
        packet = build_publish(b"\xff", b"x")
        full = NativePublishParser()
        with self.assertRaises(Exception) as full_cm:
            full.parse_all(packet)
        chunked = NativePublishParser()
        with self.assertRaises(Exception) as chunk_cm:
            for byte in packet:
                chunked.feed(bytes([byte]))
            chunked.eof()
        self.assertEqual(full_cm.exception.offset, chunk_cm.exception.offset)


if __name__ == "__main__":
    unittest.main()
