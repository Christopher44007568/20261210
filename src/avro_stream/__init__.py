"""Incremental Avro container reader with stable field identity."""

from .container import MAGIC, SYNC_LEN, ContainerReader
from .decoder import AvroRecord
from .errors import (
    AvroCodecError,
    AvroError,
    AvroFormatError,
    AvroTruncation,
)
from .events import HeaderEvent, RecordEvent, SyncEvent
from .batch import ColumnarBatch
from .events import BatchEvent
from .reader import (
    read_batches,
    read_events,
    read_records,
    stream_events,
    stream_records,
)
from .schema import FieldBinder, parse_schema

__all__ = [
    "MAGIC",
    "SYNC_LEN",
    "ContainerReader",
    "AvroRecord",
    "AvroError",
    "AvroCodecError",
    "AvroFormatError",
    "AvroTruncation",
    "HeaderEvent",
    "RecordEvent",
    "SyncEvent",
    "BatchEvent",
    "ColumnarBatch",
    "read_events",
    "read_records",
    "read_batches",
    "stream_events",
    "stream_records",
    "FieldBinder",
    "parse_schema",
]
