"""Block codecs and streaming decompression windows."""

import bz2
import lzma
import zlib

from .errors import AvroCodecError, AvroFormatError, AvroTruncation
from .primitives import Source

NULL = b"null"
DEFLATE = b"deflate"
BZIP2 = b"bzip2"
LZMA = b"xz"
SNAPPY = b"snappy"
ZSTANDARD = b"zstandard"


def open_decompressor(codec):
    if codec == DEFLATE:
        return zlib.decompressobj(-zlib.MAX_WBITS)
    if codec == BZIP2:
        return bz2.BZ2Decompressor()
    if codec == LZMA:
        return lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2}]
        )
    if codec == SNAPPY:
        raise AvroCodecError("snappy codec is not available in this build")
    if codec == ZSTANDARD:
        raise AvroCodecError("zstandard codec is not available in this build")
    raise AvroCodecError(f"unsupported codec {codec!r}")


class DecompressedSource(Source):
    """A Source fed by streaming-decompressing one retained block.

    The compressed block (trailing 16 sync bytes excluded) is consumed in
    bounded feeds, and only a bounded window of decompressed output plus the
    unconsumed compressed tail is resident at any time.  The block itself is
    already fully held by the framing layer (it must be, because the sync
    marker is validated first), so no external provider is needed and a
    shortage always means a corrupt/truncated block.
    """

    FEED = 1 << 16
    OUT_CAP = 1 << 18

    def __init__(self, codec, block, block_base, marker_len=16):
        super().__init__(bytearray(), base=block_base, finished=True)
        self.block = block
        self.block_pos = 0
        self.block_end = len(block) - marker_len
        self.dobj = open_decompressor(codec)
        self.codec = codec
        self.eof = False

    def _ensure(self, count):
        if self.pos + count <= self.end:
            return
        self._produce()
        if self.pos + count > self.end:
            raise AvroTruncation(
                "unexpected end of compressed block", self.tell()
            )

    def _produce(self):
        if self.pos:
            del self.window[:self.pos]
            self.base += self.pos
            self.pos = 0
            self.end = 0
        pending = self.window
        while len(pending) < self.OUT_CAP:
            if self.block_pos >= self.block_end:
                self.eof = True
                break
            feed = bytes(
                memoryview(self.block)[
                    self.block_pos:self.block_pos + self.FEED
                ]
            )
            try:
                produced = self.dobj.decompress(feed, self.OUT_CAP)
            except Exception as exc:
                raise AvroFormatError(
                    f"{self.codec.decode()} decompression failed: {exc}",
                    self.tell(),
                )
            consumed = len(feed) - len(self.dobj.unused_data)
            self.block_pos += consumed
            pending.extend(produced)
            if produced:
                break
        self.end = len(pending)

    def finish(self):
        """Verify the block ended exactly at the sync marker."""
        while not self.eof and self.block_pos < self.block_end:
            self._produce()
        if self.pos != self.end:
            raise AvroFormatError(
                "decompressed block contains unconsumed bytes", self.tell()
            )
        if self.block_pos != self.block_end:
            raise AvroFormatError(
                "compressed block contains trailing bytes", self.tell()
            )
