"""Parsing for Git pack index version 2."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from .errors import ChecksumError, PackFormatError

IDX_MAGIC = b"\xfftOc"
IDX_VERSION = 2


@dataclass(frozen=True)
class IdxRecord:
    oid: bytes
    offset: int
    crc32: int


class IdxIndex:
    def __init__(
        self,
        path: Path,
        records: list[IdxRecord],
        checksum_valid: bool,
        pack_checksum: bytes | None = None,
    ):
        self.path = path
        self.records = records
        self.checksum_valid = checksum_valid
        self.pack_checksum = pack_checksum
        self.by_oid: dict[bytes, IdxRecord] = {
            record.oid: record for record in records
        }
        self.offset_to_oid: dict[int, bytes] = {
            record.offset: record.oid for record in records
        }

    @classmethod
    def load(
        cls, path: str | Path, verify_checksum: bool = True
    ) -> "IdxIndex":
        index_path = Path(path)
        data = index_path.read_bytes()

        if len(data) < 8 + 256 * 4 + 20:
            raise PackFormatError(f"index file is too short: {index_path}")
        if data[:4] != IDX_MAGIC:
            raise PackFormatError(f"unsupported index magic in {index_path}")
        version = struct.unpack_from(">I", data, 4)[0]
        if version != IDX_VERSION:
            raise PackFormatError(
                f"unsupported index version {version} in {index_path}"
            )

        fanout = struct.unpack_from(">256I", data, 8)
        object_count = fanout[255]
        if any(fanout[i] > fanout[i + 1] for i in range(255)):
            raise PackFormatError(f"invalid fanout table in {index_path}")

        oid_start = 8 + 256 * 4
        crc_start = oid_start + object_count * 20
        offset_start = crc_start + object_count * 4
        offset_table_end = offset_start + object_count * 4
        trailer_start = len(data) - 20

        if offset_table_end > trailer_start:
            raise PackFormatError(f"index tables are truncated in {index_path}")

        records: list[IdxRecord] = []
        large_offset_count = 0
        for index in range(object_count):
            oid_start_local = oid_start + index * 20
            oid = data[oid_start_local : oid_start_local + 20]
            crc = struct.unpack_from(">I", data, crc_start + index * 4)[0]
            raw_offset = struct.unpack_from(">I", data, offset_start + index * 4)[0]
            if raw_offset & 0x80000000:
                large_index = raw_offset & 0x7FFFFFFF
                large_position = offset_table_end + large_index * 8
                if large_position + 8 > trailer_start:
                    raise PackFormatError(
                        f"invalid large offset reference in {index_path}"
                    )
                offset = struct.unpack_from(">Q", data, large_position)[0]
                large_offset_count = max(large_offset_count, large_index + 1)
            else:
                offset = raw_offset
            records.append(IdxRecord(oid=oid, offset=offset, crc32=crc))

        expected_large_end = offset_table_end + large_offset_count * 8
        if expected_large_end > trailer_start:
            raise PackFormatError(f"large offset table is truncated in {index_path}")

        trailing_size = len(data) - expected_large_end
        if trailing_size == 40:
            pack_checksum = data[expected_large_end : expected_large_end + 20]
        elif trailing_size == 20:
            pack_checksum = None
        else:
            raise PackFormatError(
                f"unexpected index trailing area size {trailing_size} in {index_path}"
            )

        checksum_valid = True
        if verify_checksum:
            expected_checksum = data[-20:]
            actual_checksum = hashlib.sha1(data[:-20]).digest()
            checksum_valid = expected_checksum == actual_checksum
            if not checksum_valid:
                raise ChecksumError(
                    f"index trailing checksum mismatch: {index_path}"
                )

        return cls(index_path, records, checksum_valid, pack_checksum)
