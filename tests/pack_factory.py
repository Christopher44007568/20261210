"""Small deterministic Git pack/index fixture builder for tests."""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

TYPE_CODES = {
    "commit": 1,
    "tree": 2,
    "blob": 3,
    "tag": 4,
    "ofs-delta": 6,
    "ref-delta": 7,
}


def git_oid(type_name: str, content: bytes) -> bytes:
    digest = hashlib.sha1()
    digest.update(f"{type_name} {len(content)}\0".encode("ascii"))
    digest.update(content)
    return digest.digest()


def encode_size_header(raw_type: int, payload_length: int) -> bytes:
    first = (raw_type << 4) | (payload_length & 0x0F)
    remaining = payload_length >> 4
    if remaining:
        first |= 0x80
    output = bytearray([first])
    while remaining:
        byte = remaining & 0x7F
        remaining >>= 7
        if remaining:
            byte |= 0x80
        output.append(byte)
    return bytes(output)


def encode_ofs_distance(distance: int) -> bytes:
    if distance < 0:
        raise ValueError("OFS distance must be non-negative")
    if distance < 128:
        return bytes([distance])
    low = distance & 0x7F
    high = (distance >> 7) - 1
    prefix = bytearray(encode_ofs_distance(high))
    prefix[-1] |= 0x80
    return bytes(prefix) + bytes([low])


def literal_delta(base_size: int, target: bytes) -> bytes:
    source = encode_delta_varint(base_size)
    target_header = encode_delta_varint(len(target))
    instructions = bytearray()
    for start in range(0, len(target), 127):
        chunk = target[start : start + 127]
        instructions.append(len(chunk))
        instructions.extend(chunk)
    return source + target_header + bytes(instructions)


def encode_delta_varint(value: int) -> bytes:
    output = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            output.append(byte | 0x80)
        else:
            output.append(byte)
            return bytes(output)


@dataclass
class BuiltObject:
    oid: bytes
    offset: int
    raw_type: int
    payload_length: int
    crc32: int = 0


@dataclass
class BuiltPack:
    pack_path: Path
    idx_path: Path
    objects: list[BuiltObject] = field(default_factory=list)


class PackBuilder:
    def __init__(self, directory: str | Path, name: str):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.entries: list[dict] = []
        self.offsets: list[int] = []
        self.oids: list[bytes] = []

    def add_root(self, type_name: str, content: bytes) -> bytes:
        oid = git_oid(type_name, content)
        self.entries.append(
            {
                "raw_type": TYPE_CODES[type_name],
                "payload": content,
                "content": content,
                "dependency": b"",
                "oid": oid,
            }
        )
        self.oids.append(oid)
        return oid

    def add_ofs_delta(
        self,
        target_type: str,
        target_content: bytes,
        base_index: int,
        delta: bytes | None = None,
    ) -> bytes:
        base_entry = self.entries[base_index]
        base_content = base_entry["content"]
        delta_payload = delta or literal_delta(len(base_content), target_content)
        oid = git_oid(target_type, target_content)
        self.entries.append(
            {
                "raw_type": TYPE_CODES["ofs-delta"],
                "payload": delta_payload,
                "content": target_content,
                "dependency_kind": "ofs",
                "base_index": base_index,
                "oid": oid,
            }
        )
        self.oids.append(oid)
        return oid

    def add_ref_delta(
        self,
        target_type: str,
        target_content: bytes,
        base_oid: bytes,
        base_content: bytes,
        delta: bytes | None = None,
    ) -> bytes:
        delta_payload = delta or literal_delta(len(base_content), target_content)
        oid = git_oid(target_type, target_content)
        self.entries.append(
            {
                "raw_type": TYPE_CODES["ref-delta"],
                "payload": delta_payload,
                "content": target_content,
                "dependency": base_oid,
                "oid": oid,
            }
        )
        self.oids.append(oid)
        return oid

    def build(self, write_idx: bool = True) -> BuiltPack:
        pack_path = self.directory / f"pack-{self.name}.pack"
        idx_path = self.directory / f"pack-{self.name}.idx"

        chunks = [b"PACK", struct.pack(">II", 2, len(self.entries))]
        objects: list[BuiltObject] = []
        offset = 12

        for index, entry in enumerate(self.entries):
            self.offsets.append(offset)
            dependency = entry.get("dependency", b"")
            if entry["raw_type"] == TYPE_CODES["ofs-delta"]:
                base_index = entry["base_index"]
                distance = offset - self.offsets[base_index]
                dependency = encode_ofs_distance(distance)

            header = encode_size_header(entry["raw_type"], len(entry["payload"]))
            compressed = zlib.compress(entry["payload"], level=6)
            object_bytes = header + dependency + compressed
            object_crc = zlib.crc32(object_bytes) & 0xFFFFFFFF
            chunks.append(object_bytes)
            objects.append(
                BuiltObject(
                    oid=entry["oid"],
                    offset=offset,
                    raw_type=entry["raw_type"],
                    payload_length=len(entry["payload"]),
                    crc32=object_crc,
                )
            )
            offset += len(object_bytes)

        pack_prefix = b"".join(chunks)
        pack_checksum = hashlib.sha1(pack_prefix).digest()
        pack_data = pack_prefix + pack_checksum
        pack_path.write_bytes(pack_data)

        if write_idx:
            self._write_idx(idx_path, objects, pack_checksum)

        return BuiltPack(pack_path=pack_path, idx_path=idx_path, objects=objects)

    def _write_idx(
        self,
        idx_path: Path,
        objects: list[BuiltObject],
        pack_checksum: bytes | None = None,
    ) -> None:
        ordered = sorted(objects, key=lambda item: item.oid)
        count = len(ordered)
        fanout = [0] * 256
        for item in ordered:
            fanout[item.oid[0]] += 1
        cumulative = 0
        for first_byte in range(256):
            cumulative += fanout[first_byte]
            fanout[first_byte] = cumulative

        data = bytearray(b"\xfftOc" + struct.pack(">I", 2))
        data.extend(struct.pack(">256I", *fanout))
        for item in ordered:
            data.extend(item.oid)
        for item in ordered:
            data.extend(struct.pack(">I", item.crc32))
        for item in ordered:
            data.extend(struct.pack(">I", item.offset))
        if pack_checksum is None:
            pack_path = idx_path.with_suffix(".pack")
            if pack_path.is_file():
                pack_checksum = pack_path.read_bytes()[-20:]
            else:
                pack_checksum = b"\0" * 20
        data.extend(pack_checksum)
        checksum = hashlib.sha1(bytes(data)).digest()
        data.extend(checksum)
        idx_path.write_bytes(bytes(data))
