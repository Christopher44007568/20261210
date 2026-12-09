"""Convenience one-shot and record-only reading helpers."""

from .container import ContainerReader
from .events import BatchEvent


def read_events(data):
    """Parse a complete container and return every event in order."""
    reader = ContainerReader()
    return reader.read_all([data])


def read_records(data):
    """Parse a complete container and return decoded records in order."""
    return [event.record for event in read_events(data) if hasattr(event, "record")]


def stream_events(chunks):
    """Yield events from an iterable of arbitrarily sized byte chunks."""
    reader = ContainerReader()
    for chunk in chunks:
        yield from reader.feed(chunk)
    yield from reader.finish()


def stream_records(chunks):
    for event in stream_events(chunks):
        if hasattr(event, "record"):
            yield event.record


def read_batches(data):
    """Parse a container and return columnar batches (native fast path).

    Flat schemas are decoded natively into :class:`ColumnarBatch` objects with
    no per-record Python allocation; non-flat blocks raise an error because
    they require the general record-oriented :func:`read_events` path.
    """
    reader = ContainerReader()
    reader.emit_batches = True
    events = reader.read_all([data])
    return [event.batch for event in events if isinstance(event, BatchEvent)]
