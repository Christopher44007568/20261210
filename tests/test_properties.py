import unittest

from mqtt5_publish import PublishStreamParser
from mqtt5_publish.errors import MqttProtocolError

from tests.support import build_publish, property_tlv, utf8_string


class PropertyTableTests(unittest.TestCase):
    def test_all_publish_properties_preserve_order_and_values(self):
        properties = b"".join([
            property_tlv(0x01, b"\x01"),
            property_tlv(0x02, (1234567).to_bytes(4, "big")),
            property_tlv(0x03, utf8_string("application/json")),
            property_tlv(0x08, utf8_string("reply/topic")),
            property_tlv(0x09, utf8_string(bytes([0x00, 0xFF, 0x10]))),
            property_tlv(0x0B, b"\x01"),
            property_tlv(0x0B, b"\x80\x01"),
            property_tlv(0x26, utf8_string("device") + utf8_string("dev-1")),
            property_tlv(0x26, utf8_string("zone") + utf8_string("shanghai")),
            property_tlv(0x23, (42).to_bytes(2, "big")),
        ])
        packet = build_publish("topic", b"payload", properties=properties)
        message = PublishStreamParser().parse_all(packet)[0]

        expected = [
            (1, "Payload Format Indicator", 1),
            (2, "Message Expiry Interval", 1_234_567),
            (3, "Content Type", "application/json"),
            (8, "Response Topic", "reply/topic"),
            (9, "Correlation Data", b"\x00\xff\x10"),
            (11, "Subscription Identifier", 1),
            (11, "Subscription Identifier", 128),
            (38, "User Property", ("device", "dev-1")),
            (38, "User Property", ("zone", "shanghai")),
            (35, "Topic Alias", 42),
        ]
        self.assertEqual(message.properties.as_list(), expected)
        self.assertEqual(message.properties.raw, properties)
        self.assertEqual(message.properties.user_properties,
                         (("device", "dev-1"), ("zone", "shanghai")))
        self.assertEqual(message.properties.subscription_identifiers, (1, 128))
        self.assertEqual(message.topic_alias, 42)

    def test_unknown_property_bytes_are_not_dropped(self):
        unknown_tlv = property_tlv(0x7F, b"custom-extension-value")
        packet = build_publish("topic", b"p", properties=unknown_tlv)
        message = PublishStreamParser().parse_all(packet)[0]
        self.assertEqual(len(message.properties), 1)
        entry = message.properties.entries[0]
        self.assertEqual(entry.identifier, 0x7F)
        self.assertEqual(entry.raw, unknown_tlv)
        self.assertEqual(message.properties.raw, unknown_tlv)

    def test_duplicate_single_value_property_is_rejected(self):
        properties = property_tlv(0x03, utf8_string("a")) + property_tlv(0x03, utf8_string("b"))
        packet = build_publish("topic", properties=properties)
        with self.assertRaises(MqttProtocolError):
            PublishStreamParser().parse_all(packet)

    def test_empty_property_block_is_valid(self):
        packet = build_publish("topic", b"")
        message = PublishStreamParser().parse_all(packet)[0]
        self.assertEqual(len(message.properties), 0)
        self.assertEqual(message.properties.raw, b"")


if __name__ == "__main__":
    unittest.main()
