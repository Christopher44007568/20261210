"""Fragment-safe MQTT 5 PUBLISH parsing toolkit."""

from .errors import (
    ErrorRecord,
    IncompleteStreamError,
    Mqtt5Error,
    MqttParseError,
    MqttProtocolError,
    TopicAliasInvalidError,
)
from .model import PublishMessage
from .parser import (
    PUBLISH_TYPE,
    PublishStreamParser,
    PublishSubscriber,
    iter_fragmented_publishes,
    parse_publish_stream,
)
from .properties import Property, PropertyTable, PropertySpec, PROPERTY_SPECS
from .vbi import MAX_VBI, Vbi, decode_vbi, encode_vbi
from .native_binding import NativePublishParser, native_available

__version__ = "0.1.0"

__all__ = [
    "ErrorRecord",
    "IncompleteStreamError",
    "Mqtt5Error",
    "MqttParseError",
    "MqttProtocolError",
    "NativePublishParser",
    "PUBLISH_TYPE",
    "Property",
    "PropertySpec",
    "PropertyTable",
    "PROPERTY_SPECS",
    "PublishMessage",
    "PublishStreamParser",
    "PublishSubscriber",
    "TopicAliasInvalidError",
    "MAX_VBI",
    "Vbi",
    "decode_vbi",
    "encode_vbi",
    "iter_fragmented_publishes",
    "native_available",
    "parse_publish_stream",
]
