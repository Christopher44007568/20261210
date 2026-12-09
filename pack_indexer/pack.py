"""Streaming reader and scanner for Git pack files."""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ChecksumError, PackFormatError
from .idx import IdxIndex

PACK_MAGIC = b"PACK"
SUPPORTED_PACK_VERSIONS = (2, 3)
TYPE_COMMIT = 1
TYPE_TREE = 2
TYPE_BLOB = 3
TYPE_TAG = 4
TYPE_OFS_DELTA = 6
TYPE_REF_DELTA = 7

PACK_TYPE_NAMES = {
    TYPE_COMMIT: "commit",
    TYPE_TREE: "tree",
    TYPE_BLOB: "blob",
    TYPE_TAG: "tag",
    TYPE_OFS_DELTA: "ofs-delta",
    TYPE_REF_DELTA: "ref-delta",
}

RESOLVED_TYPE_NAMES = {
    TYPE_COMMIT: "commit",
    TYPE_TREE: "tree",
    TYPE_BLOB: "blob",
    TYPE_TAG: "tag",
}

DELTA_TYPES = frozenset({TYPE_OFS_DELTA, TYPE_REF_DELTA})


@dataclass
class PackEntry:
    index: int
    offset: int
    header_end: int
    data_offset: int
    end_offset: int
    raw_type: int
    pack_type: str
    payload_length: int
    base_offset: int | None = None
    base_oid: bytes | None = None
    oid: bytes | None = None
    crc32: int | None = None


@dataclass
class PackFile:
    path: Path
    idx_path: Path | None
    version: int
    object_count: int
    size: int
    expected_checksum: bytes
    entries: list[PackEntry] = field(default_factory=list)
    by_offset: dict[int, PackEntry] = field(default_factory=dict)
    idx: IdxIndex | None = None
    duplicate_oids: list[bytes] = field(default_factory=list)
    pack_checksum_valid: bool = False

    @property
    def pack_id(self) -> str:
        return self.path.stem


def _read_byte(handle) -> int:
    byte = handle.read(1)
    if not byte:
        raise PackFormatError("unexpected end of pack object header")
    return byte[0]


def _read_exact(handle, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = handle.read(remaining)
        if not chunk:
            raise PackFormatError("unexpected end of pack file")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _zlib_chunk_size(expected_length: int | None) -> int:
    if expected_length is None:
        return 1 << 20
    return min(1 << 20, max(4096, expected_length // 4 + 1024))


def _consume_zlib_stream(handle, expected_length: int | None = None) -> None:
    """Inflate just enough to find the end of one zlib object."""
    decompressor = zlib.decompressobj()
    chunk_size = _zlib_chunk_size(expected_length)
    while not decompressor.eof:
        chunk = handle.read(chunk_size)
        if not chunk:
            raise PackFormatError("truncated zlib object in pack")
        try:
            decompressor.decompress(chunk)
        except zlib.error as exc:
            raise PackFormatError(f"invalid zlib data in pack: {exc}") from exc

    unused = decompressor.unused_data
    if unused:
        handle.seek(handle.tell() - len(unused))


def _hash_file_prefix(path: Path, prefix_length: int) -> bytes:
    digest = hashlib.sha1()
    with path.open("rb", buffering=1 << 20) as handle:
        remaining = prefix_length
        while remaining > 0:
            chunk = handle.read(min(1 << 20, remaining))
            if not chunk:
                raise PackFormatError(f"pack is shorter than expected: {path}")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.digest()


def infer_pack_and_idx(path: str | Path) -> tuple[Path, Path | None]:
    given = Path(path)
    if given.is_dir():
        packs = sorted(given.glob("*.pack"))
        if len(packs) == 1:
            given = packs[0]
        elif packs:
            raise PackFormatError(
                f"directory contains multiple packs; pass a .pack/.idx or repository: {given}"
            )
        else:
            raise PackFormatError(f"no .pack file in directory: {given}")

    if given.suffix == ".idx":
        pack_path = given.with_suffix(".pack")
        idx_path = given
    else:
        pack_path = given.with_suffix(".pack") if given.suffix != ".pack" else given
        candidate_idx = pack_path.with_suffix(".idx")
        idx_path = candidate_idx if candidate_idx.is_file() else None

    if not pack_path.is_file():
        raise PackFormatError(f"pack file does not exist: {pack_path}")
    return pack_path, idx_path


def open_pack(
    path: str | Path,
    idx_path: str | Path | None = None,
    verify_checksums: bool = True,
) -> PackFile:
    pack_path, inferred_idx = infer_pack_and_idx(path)
    index_path = Path(idx_path) if idx_path is not None else inferred_idx
    size = pack_path.stat().st_size
    if size < 12 + 20:
        raise PackFormatError(f"pack file is too short: {pack_path}")

    idx = None
    if index_path is not None and index_path.is_file():
        idx = IdxIndex.load(index_path, verify_checksum=verify_checksums)

    pack = PackFile(
        path=pack_path,
        idx_path=index_path if index_path is not None and index_path.is_file() else None,
        version=0,
        object_count=0,
        size=size,
        expected_checksum=b"",
        idx=idx,
    )

    offset_boundaries: dict[int, int] = {}
    if idx is not None:
        sorted_offsets = sorted(idx.offset_to_oid)
        trailer_offset = size - 20
        offset_boundaries = {
            offset: (
                sorted_offsets[index + 1]
                if index + 1 < len(sorted_offsets)
                else trailer_offset
            )
            for index, offset in enumerate(sorted_offsets)
        }

    with pack_path.open("rb", buffering=1 << 20) as handle:
        header = _read_exact(handle, 12)
        if header[:4] != PACK_MAGIC:
            raise PackFormatError(f"bad pack magic in {pack_path}")
        version, object_count = struct.unpack(">II", header[4:12])
        if version not in SUPPORTED_PACK_VERSIONS:
            raise PackFormatError(f"unsupported pack version {version} in {pack_path}")
        pack.version = version
        pack.object_count = object_count

        for entry_index in range(object_count):
            offset = handle.tell()
            first = _read_byte(handle)
            raw_type = (first >> 4) & 0x07
            if raw_type not in PACK_TYPE_NAMES:
                raise PackFormatError(
                    f"unsupported pack object type {raw_type} at offset {offset}"
                )

            payload_length = first & 0x0F
            shift = 4
            continuation_byte = first
            while continuation_byte & 0x80:
                continuation_byte = _read_byte(handle)
                payload_length |= (continuation_byte & 0x7F) << shift
                shift += 7
                if shift > 64:
                    raise PackFormatError(
                        f"object length variable integer is too large at offset {offset}"
                    )
            header_end = handle.tell()

            base_offset = None
            base_oid = None
            if raw_type == TYPE_OFS_DELTA:
                encoded_offset = 0
                while True:
                    byte = _read_byte(handle)
                    encoded_offset = (encoded_offset << 7) | (byte & 0x7F)
                    if byte & 0x80:
                        encoded_offset += 1
                    else:
                        break
                base_offset = offset - encoded_offset
                if base_offset < 0:
                    raise PackFormatError(
                        f"OFS delta at offset {offset} points before pack start"
                    )
            elif raw_type == TYPE_REF_DELTA:
                base_oid = _read_exact(handle, 20)

            data_offset = handle.tell()
            if idx is not None:
                end_offset = offset_boundaries.get(offset)
                if end_offset is None or end_offset < data_offset:
                    raise PackFormatError(
                        f"index boundary for object at offset {offset} is invalid: {pack_path}"
                    )
                handle.seek(end_offset)
            else:
                _consume_zlib_stream(handle, payload_length)
                end_offset = handle.tell()

            entry = PackEntry(
                index=entry_index,
                offset=offset,
                header_end=header_end,
                data_offset=data_offset,
                end_offset=end_offset,
                raw_type=raw_type,
                pack_type=PACK_TYPE_NAMES[raw_type],
                payload_length=payload_length,
                base_offset=base_offset,
                base_oid=base_oid,
            )
            pack.entries.append(entry)
            pack.by_offset[offset] = entry

        trailer_offset = size - 20
        if idx is None and handle.tell() != trailer_offset:
            raise PackFormatError(
                f"pack {pack_path} has {handle.tell()} bytes before trailer; "
                f"expected {trailer_offset}"
            )
        handle.seek(trailer_offset)
        pack.expected_checksum = _read_exact(handle, 20)

    if verify_checksums:
        actual_checksum = _hash_file_prefix(pack_path, size - 20)
        pack.pack_checksum_valid = actual_checksum == pack.expected_checksum
        if not pack.pack_checksum_valid:
            raise ChecksumError(f"pack trailing checksum mismatch: {pack_path}")
        if (
            idx is not None
            and idx.pack_checksum is not None
            and idx.pack_checksum != pack.expected_checksum
        ):
            raise ChecksumError(
                f"index pack checksum does not match pack trailer: {pack_path}"
            )
    else:
        pack.pack_checksum_valid = True

    if idx is not None:
        seen_oids: set[bytes] = set()
        for record in idx.records:
            entry = pack.by_offset.get(record.offset)
            if entry is None:
                raise PackFormatError(
                    f"index record offset {record.offset} has no pack object in {pack_path}"
                )
            entry.oid = record.oid
            entry.crc32 = record.crc32
            if record.oid in seen_oids:
                pack.duplicate_oids.append(record.oid)
            seen_oids.add(record.oid)

    return pack


def inflate_entry(entry: PackEntry, pack_path: str | Path) -> bytes:
    return inflate_at(pack_path, entry.data_offset, entry.payload_length)


def inflate_entry_handle(handle, entry: PackEntry) -> bytes:
    return inflate_at_handle(handle, entry.data_offset, entry.payload_length)


def inflate_at(
    path: str | Path,
    offset: int,
    expected_length: int | None = None,
) -> bytes:
    with Path(path).open("rb", buffering=1 << 20) as handle:
        return bytes(inflate_at_handle(handle, offset, expected_length))


def inflate_at_handle(
    handle,
    offset: int,
    expected_length: int | None = None,
) -> bytes:
    decompressor = zlib.decompressobj()
    output = bytearray()
    chunk_size = _zlib_chunk_size(expected_length)
    handle.seek(offset)
    while not decompressor.eof:
        chunk = handle.read(chunk_size)
        if not chunk:
            raise PackFormatError(f"truncated zlib stream at offset {offset}")
        try:
            piece = decompressor.decompress(chunk)
        except zlib.error as exc:
            raise PackFormatError(
                f"invalid zlib stream at offset {offset}: {exc}"
            ) from exc
        output.extend(piece)
    if expected_length is not None and len(output) != expected_length:
        raise PackFormatError(
            f"inflated length {len(output)} != header length {expected_length} "
            f"at offset {offset}"
        )
    return output


def git_object_id(type_name: str, content: bytes | bytearray | memoryview) -> bytes:
    digest = hashlib.sha1()
    digest.update(f"{type_name} {len(content)}\0".encode("ascii"))
    digest.update(content)
    return digest.digest()


def read_loose_object(path: str | Path) -> tuple[str, bytes, bytes]:
    object_path = Path(path)
    try:
        compressed = object_path.read_bytes()
        data = zlib.decompress(compressed)
    except (OSError, zlib.error) as exc:
        raise PackFormatError(f"cannot read loose object {object_path}: {exc}") from exc

    nul = data.find(b"\0")
    if nul <= 0:
        raise PackFormatError(f"invalid loose object header: {object_path}")
    try:
        type_text, size_text = data[:nul].decode("ascii").split(" ", 1)
        expected_size = int(size_text)
    except (UnicodeDecodeError, ValueError) as exc:
        raise PackFormatError(f"invalid loose object header: {object_path}") from exc

    content = data[nul + 1 :]
    if len(content) != expected_size:
        raise ChecksumError(f"loose object length mismatch: {object_path}")
    oid = git_object_id(type_text, content)
    expected_hex = object_path.parent.name + object_path.name
    if oid.hex() != expected_hex:
        raise ChecksumError(f"loose object id mismatch: {object_path}")
    return type_text, content, oid
