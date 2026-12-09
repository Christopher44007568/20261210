"""Events emitted by the container reader."""


class RecordEvent:
    __slots__ = ("record", "block_index", "record_index", "offset")

    def __init__(self, record, block_index, record_index, offset):
        self.record = record
        self.block_index = block_index
        self.record_index = record_index
        self.offset = offset

    def __repr__(self):
        return (
            f"RecordEvent(block={self.block_index}, "
            f"record={self.record_index}, offset={self.offset})"
        )


class SyncEvent:
    """Emitted once a block's 16-byte sync marker has been verified."""

    __slots__ = ("block_index", "offset", "sync")

    def __init__(self, block_index, offset, sync):
        self.block_index = block_index
        self.offset = offset
        self.sync = bytes(sync)

    def __repr__(self):
        return f"SyncEvent(block={self.block_index}, offset={self.offset})"


class HeaderEvent:
    """Emitted when a container header (possibly a re-header) is parsed."""

    __slots__ = ("offset", "schema", "codec", "sync")

    def __init__(self, offset, schema, codec, sync):
        self.offset = offset
        self.schema = schema
        self.codec = bytes(codec)
        self.sync = bytes(sync)

    def __repr__(self):
        return f"HeaderEvent(offset={self.offset}, codec={self.codec!r})"


class BatchEvent:
    """A whole block decoded into a columnar batch (native fast path)."""

    __slots__ = ("block_index", "offset", "batch", "sync")

    def __init__(self, block_index, offset, batch, sync):
        self.block_index = block_index
        self.offset = offset
        self.batch = batch
        self.sync = bytes(sync)

    def __repr__(self):
        return (
            f"BatchEvent(block={self.block_index}, "
            f"rows={len(self.batch)}, offset={self.offset})"
        )
