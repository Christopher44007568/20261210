"""Streaming Avro container reader.

One linear parser serves both incremental and one-shot reads.  The framing
layer owns a ``bytearray`` and a queue of pending chunks; the decoder's
:class:`~avro_stream.primitives.Source` drains every queued chunk through a
provider callback inside a single read, so parsing never restarts a partial
step.  When the queue is empty and the stream is unfinished the read raises
:class:`~avro_stream.primitives.NeedData` and the pump pauses until the next
:meth:`ContainerReader.feed`; once :meth:`ContainerReader.finish` is called
the identical shortage becomes
:class:`~avro_stream.errors.AvroTruncation` at the identical offset.

Only one block (plus a bounded decompression window) is resident, and a block
is decoded only after its 16-byte sync marker has been collected and
verified.
"""

from .codecs import DecompressedSource, NULL
from .decoder import build_decoder
from .errors import AvroFormatError, AvroTruncation
from .events import BatchEvent, HeaderEvent, RecordEvent, SyncEvent
from .primitives import NeedData, Source
from .schema import FieldBinder, parse_schema

MAGIC = b"Obj\x01"
SYNC_LEN = 16


class ContainerReader:
    def __init__(self):
        self.buffer = bytearray()
        self.base = 0
        self.binder = FieldBinder()
        self.sync = None
        self.codec = NULL
        self.schema = None
        self.block_number = 0
        self.global_record_number = 0
        self._inbox = []
        self._final = False
        self._source = Source(
            self.buffer, 0, provider=self._provide, finished=False
        )
        self._header_seen = False
        self._header_stage = 0
        self._header_meta = None
        self._header_start = 0
        self._meta_state = 0
        self._meta_remaining = 0
        self._meta_key = None
        self._meta_key_len = 0
        self._meta_val_len = 0
        self._block_stage = 0
        self._block_records_left = 0
        self._block_index = 0
        self._block_size = 0
        self._payload_start = 0
        self.emit_batches = False

    # ---- public API -----------------------------------------------------

    def feed(self, chunk):
        if chunk:
            self._inbox.append(bytes(chunk))
        return self._pump()

    def finish(self):
        self._final = True
        self._source.finished = True
        events = self._pump()
        if self.buffer or not self._header_seen:
            raise AvroTruncation(
                "unexpected end of stream", self.base + len(self.buffer)
            )
        return events

    def read_all(self, chunks):
        events = []
        for chunk in chunks:
            events.extend(self.feed(chunk))
        events.extend(self.finish())
        return events

    # ---- byte provider --------------------------------------------------

    def _provide(self, source):
        if not self._inbox:
            return False
        while self._inbox:
            self.buffer.extend(self._inbox.pop(0))
        source.end = len(self.buffer)
        return True

    def _pump(self):
        events = []
        source = self._source
        while True:
            try:
                if not self._header_seen:
                    if len(self.buffer) - source.pos < len(MAGIC):
                        if not self._provide(source):
                            break
                    self._read_header(source, events)
                    if self._header_meta is None:
                        self._header_seen = True
                        self._compact(source)
                    continue
                if source.pos >= source.end:
                    if not self._provide(source):
                        break
                if self._block_stage == 0 and self._peek_magic(source):
                    self._header_seen = False
                    continue
                if (
                    self._block_stage == 0
                    and not self._final
                    and self._magic_prefix_pending(source)
                ):
                    if not self._provide(source):
                        break
                    if self._peek_magic(source):
                        self._header_seen = False
                        continue
                    break
                self._read_block(source, events)
                if self._block_stage == 0:
                    self._compact(source)
            except NeedData:
                break
        return events

    def _compact(self, source):
        if source.pos:
            consumed = source.pos
            del self.buffer[:consumed]
            self.base += consumed
            source.reset(self.buffer, self.base)

    def _peek_magic(self, source):
        if len(self.buffer) - source.pos < len(MAGIC):
            return False
        return bytes(source.window[source.pos:source.pos + len(MAGIC)]) == MAGIC

    def _magic_prefix_pending(self, source):
        """True while buffered bytes are a strict (incomplete) MAGIC prefix.

        At a block boundary an incomplete magic could be the start of a
        concatenated header; waiting for more bytes disambiguates it from a
        block count whose first byte merely equals the magic's first byte.
        """
        available = len(self.buffer) - source.pos
        if available <= 0 or available >= len(MAGIC):
            return False
        return bytes(source.window[source.pos:source.pos + available]) == MAGIC[:available]

    # ---- header ---------------------------------------------------------

    def _read_header(self, source, events):
        if self._header_stage == 0:
            start = source.tell()
            if source.read(len(MAGIC)) != MAGIC:
                raise AvroFormatError(
                    "not an Avro object container file", start
                )
            self._header_start = start
            self._header_meta = {}
            self._meta_remaining = 0
            self._meta_state = 0
            self._header_stage = 1

        metadata = self._header_meta
        if self._header_stage == 1:
            # _meta_state:
            # 0 = next entry count, 1 = key length, 2 = key bytes,
            # 3 = value length, 4 = value bytes
            while True:
                if self._meta_state == 0:
                    entry_count = source.read_long()
                    if entry_count == 0:
                        self._header_stage = 2
                        break
                    if entry_count < 0:
                        source.read_long()
                        entry_count = -entry_count
                    self._meta_remaining = entry_count
                    self._meta_state = 1
                if self._meta_state == 1:
                    self._meta_key_len = source.read_long()
                    self._meta_state = 2
                if self._meta_state == 2:
                    self._meta_key = source.read(
                        self._meta_key_len
                    ).decode("utf-8")
                    self._meta_state = 3
                if self._meta_state == 3:
                    self._meta_val_len = source.read_long()
                    self._meta_state = 4
                if self._meta_state == 4:
                    metadata[self._meta_key] = source.read(
                        self._meta_val_len
                    )
                    self._meta_remaining -= 1
                    self._meta_state = (
                        1 if self._meta_remaining else 0
                    )

        if self._header_stage != 2:
            return
        sync = source.read(SYNC_LEN)
        start = self._header_start
        if self.sync is not None and sync != self.sync:
            raise AvroFormatError("re-header changed the sync marker", start)
        schema_json = metadata.get("avro.schema")
        if schema_json is None:
            raise AvroFormatError("header missing avro.schema", start)
        schema = parse_schema(schema_json)
        codec = metadata.get("avro.codec", NULL)
        if not isinstance(codec, (bytes, bytearray)):
            codec = codec.encode("utf-8")
        self.codec = bytes(codec)
        self.sync = sync
        self.schema = schema
        self._decode = build_decoder(schema, self.binder)
        self.block_number = 0
        events.append(HeaderEvent(start, schema, self.codec, sync))
        self._header_stage = 0
        self._header_meta = None
        self._meta_state = 0

    # ---- blocks ---------------------------------------------------------

    def _read_block(self, source, events):
        if self._block_stage == 0 and self._peek_magic(source):
            self._header_seen = False
            return
        # _block_stage:
        # 0 = count, 1 = size (negative count only), 2 = records+sync (null),
        # 3 = assembled compressed block decode, 5 = zero block sync
        if self._block_stage == 0:
            count = source.read_long()
            if count == 0:
                self._block_stage = 5
            if count < 0:
                self._block_records_left = -count
                self._block_stage = 1
            else:
                self._block_records_left = count
                self._block_size = -1
                self._block_stage = 4

        if self._block_stage == 5:
            marker_offset = source.tell()
            marker = source.read(SYNC_LEN)
            if marker != self.sync:
                raise AvroFormatError(
                    "block sync marker mismatch", marker_offset
                )
            events.append(
                SyncEvent(self.block_number, marker_offset, marker)
            )
            self.block_number += 1
            self._reset_block_state()
            return

        if self._block_stage == 1:
            block_size = source.read_long()
            if block_size < 0:
                raise AvroFormatError("negative block size", source.tell())
            self._block_size = block_size
            self._payload_start = source.pos
            self._block_stage = 3

        if self._block_stage == 3:
            block, block_base = self._sized_block(source)
            self._decode_assembled(block, block_base, events)
            self._reset_block_state()

        if self._block_stage == 4:
            block, block_base = self._sync_terminated_block(source)
            self._decode_assembled(block, block_base, events)
            self._reset_block_state()

    def _reset_block_state(self):
        self._block_stage = 0
        self._block_records_left = 0
        self._block_index = 0
        self._block_size = 0
        self._payload_start = 0

    def _decode_assembled(self, block, block_base, events):
        marker = bytes(block[-SYNC_LEN:])
        if marker != self.sync:
            raise AvroFormatError(
                "block sync marker mismatch",
                block_base + len(block) - SYNC_LEN,
            )
        self._decode_block(block, block_base, self._block_records_left, events)
        self._block_index = 0

    def _sized_block(self, source):
        total = self._block_size + SYNC_LEN
        source._ensure(total)
        start = source.pos
        block = bytearray(source.read(total))
        return block, self.base + start

    def _sync_terminated_block(self, source):
        start = source.pos
        sync = self.sync
        probe = start
        while True:
            limit = len(self.buffer) - SYNC_LEN
            while probe <= limit:
                if self.buffer[probe] == sync[0] and bytes(
                    self.buffer[probe:probe + SYNC_LEN]
                ) == sync:
                    source.pos = probe + SYNC_LEN
                    return (
                        bytearray(self.buffer[start:probe + SYNC_LEN]),
                        self.base + start,
                    )
                probe += 1
            if not self._provide(source):
                raise NeedData

    def _decode_block(self, block, block_base, record_count, events):
        if self.codec == NULL:
            self._decode_null_block(
                block, block_base, record_count, events
            )
        else:
            self._decode_compressed_block(
                block, block_base, record_count, events
            )
        events.append(
            SyncEvent(
                self.block_number,
                block_base + len(block) - SYNC_LEN,
                bytes(block[-SYNC_LEN:]),
            )
        )
        self.block_number += 1

    def _decode_null_block(self, block, block_base, record_count, events):
        payload = bytearray(block[:len(block) - SYNC_LEN])
        if self.emit_batches:
            if self._emit_batch(
                payload, record_count, block_base, block[-SYNC_LEN:], events
            ):
                return
        source = Source(payload, base=block_base, finished=True)
        for index in range(record_count):
            record_offset = source.tell()
            record = self._decode(source)
            self.global_record_number += 1
            events.append(
                RecordEvent(
                    record, self.block_number, index, record_offset
                )
            )
        if source.pos != source.end:
            raise AvroFormatError(
                "block payload contains unconsumed bytes", source.tell()
            )

    def _decode_compressed_block(self, block, block_base, record_count, events):
        payload = DecompressedSource(
            self.codec, block, block_base, marker_len=SYNC_LEN
        )
        if self.emit_batches:
            assembled = self._decompress_all(block)
            if self._emit_batch(
                assembled, record_count, block_base, block[-SYNC_LEN:], events
            ):
                return
            payload = DecompressedSource(
                self.codec, block, block_base, marker_len=SYNC_LEN
            )
        for index in range(record_count):
            record_offset = payload.tell()
            record = self._decode(payload)
            self.global_record_number += 1
            events.append(
                RecordEvent(
                    record, self.block_number, index, record_offset
                )
            )
        payload.finish()

    def _decompress_all(self, block):
        from .codecs import open_decompressor

        marker_len = SYNC_LEN
        decompressor = open_decompressor(self.codec)
        compressed = bytes(block[:len(block) - marker_len])
        return bytearray(decompressor.decompress(compressed))

    def _emit_batch(self, payload, record_count, block_base, marker, events):
        try:
            from .batch import ColumnarBatch
            from .native.flat import flat_columns
            from .native.loader import decode_flat_block

            columns = flat_columns(self.schema)
            if columns is None:
                return False
            result = decode_flat_block(payload, columns, record_count)
            if result is None:
                return False
        except Exception:
            return False
        batch = ColumnarBatch(
            self.schema,
            self.binder,
            result,
            self.block_number,
            block_base,
        )
        self.global_record_number += record_count
        events.append(
            BatchEvent(self.block_number, block_base, batch, marker)
        )
        return True
