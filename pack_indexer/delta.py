"""Git delta instruction decoding and application."""

from __future__ import annotations

from .errors import ChainIntegrityError


def read_delta_varint(
    data: bytes | bytearray | memoryview, pos: int
) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ChainIntegrityError("truncated delta variable-length integer")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, pos
        shift += 7
        if shift > 63:
            raise ChainIntegrityError("delta variable-length integer is too large")


def decode_delta_header(
    delta: bytes | bytearray | memoryview,
) -> tuple[int, int, int]:
    source_size, pos = read_delta_varint(delta, 0)
    target_size, pos = read_delta_varint(delta, pos)
    return source_size, target_size, pos


def apply_delta(
    base: bytes | bytearray | memoryview,
    delta: bytes | bytearray | memoryview,
) -> bytearray:
    source_size, target_size, pos = decode_delta_header(delta)
    if source_size != len(base):
        raise ChainIntegrityError(
            f"delta source size {source_size} does not match base length {len(base)}"
        )
    if target_size > (1 << 63) - 1:
        raise ChainIntegrityError("delta target size is out of range")

    result = bytearray(target_size)
    output_pos = 0
    delta_len = len(delta)

    while pos < delta_len:
        opcode = delta[pos]
        pos += 1

        if opcode & 0x80:
            copy_offset = 0
            copy_length = 0

            if opcode & 0x01:
                copy_offset |= delta[pos]
                pos += 1
            if opcode & 0x02:
                copy_offset |= delta[pos] << 8
                pos += 1
            if opcode & 0x04:
                copy_offset |= delta[pos] << 16
                pos += 1
            if opcode & 0x08:
                copy_offset |= delta[pos] << 24
                pos += 1

            if opcode & 0x10:
                copy_length |= delta[pos]
                pos += 1
            if opcode & 0x20:
                copy_length |= delta[pos] << 8
                pos += 1
            if opcode & 0x40:
                copy_length |= delta[pos] << 16
                pos += 1

            if copy_length == 0:
                copy_length = 0x10000

            source_end = copy_offset + copy_length
            output_end = output_pos + copy_length
            if copy_offset < 0 or source_end > len(base):
                raise ChainIntegrityError("delta copy crosses base boundary")
            if output_end > target_size:
                raise ChainIntegrityError("delta copy crosses target boundary")

            copy_chunk_size = 1 << 20
            copied = 0
            while copied < copy_length:
                chunk_length = min(copy_chunk_size, copy_length - copied)
                source_start = copy_offset + copied
                target_start = output_pos + copied
                result[target_start : target_start + chunk_length] = base[
                    source_start : source_start + chunk_length
                ]
                copied += chunk_length
            output_pos = output_end
        else:
            insert_length = opcode
            output_end = output_pos + insert_length
            input_end = pos + insert_length
            if output_end > target_size or input_end > delta_len:
                raise ChainIntegrityError("delta literal insertion crosses boundary")
            if insert_length:
                result[output_pos:output_end] = delta[pos:input_end]
            pos = input_end
            output_pos = output_end

    if pos != delta_len:
        raise ChainIntegrityError("delta has trailing instruction bytes")
    if output_pos != target_size:
        raise ChainIntegrityError(
            f"delta produced {output_pos} bytes but target header says {target_size}"
        )
    return result
