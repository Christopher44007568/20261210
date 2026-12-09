"""Minimal Avro container writer used by the test suite and benchmarks.

Supports the codecs the reader can decode and lets tests craft edge cases
such as zero-record blocks, positive block counts (no explicit size) and
concatenated/changed-schema containers.
"""

import bz2
import json
import lzma
import os
import zlib

from .codecs import BZIP2, DEFLATE, LZMA, NULL

MAGIC = b"Obj\x01"
SYNC_LEN = 16


def _as_schema(schema):
    from .schema import parse_schema

    if hasattr(schema, "kind"):
        return schema
    return parse_schema(schema)


def encode_long(value):
    zigzag = (value << 1) ^ (value >> 63)
    out = bytearray()
    while True:
        byte = zigzag & 0x7F
        zigzag >>= 7
        if zigzag:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def encode_value(schema, value):
    kind = schema.kind
    if kind == "primitive":
        return _encode_primitive(schema.name, value)
    if kind == "record":
        out = bytearray()
        for field in schema.fields:
            out += encode_value(field.type, value[field.name])
        return bytes(out)
    if kind == "enum":
        return encode_long(schema.symbols.index(value))
    if kind == "array":
        out = bytearray()
        if value:
            out += encode_long(len(value))
            for item in value:
                out += encode_value(schema.items, item)
        out += encode_long(0)
        return bytes(out)
    if kind == "map":
        out = bytearray()
        if value:
            out += encode_long(len(value))
            for key, item in value.items():
                out += encode_primitive("string", key)
                out += encode_value(schema.values, item)
        out += encode_long(0)
        return bytes(out)
    if kind == "union":
        for index, branch in enumerate(schema.branches):
            if _matches(branch, value):
                return encode_long(index) + encode_value(branch, value)
        raise ValueError(f"no union branch matches {value!r}")
    if kind == "fixed":
        raw = bytes(value)
        if len(raw) != schema.size:
            raise ValueError("fixed size mismatch")
        return raw
    raise ValueError(f"cannot encode {kind!r}")


def _matches(branch, value):
    if branch.kind == "primitive":
        if branch.name == "null":
            return value is None
        if branch.name == "bytes":
            return isinstance(value, (bytes, bytearray))
        if branch.name in ("string",):
            return isinstance(value, str)
        if branch.name == "boolean":
            return isinstance(value, bool)
        if branch.name in ("int", "long", "float", "double"):
            return isinstance(value, (int, float)) and not isinstance(
                value, bool
            )
        return value is not None
    if branch.kind == "record":
        return isinstance(value, dict)
    if branch.kind == "enum":
        return isinstance(value, str)
    if branch.kind == "fixed":
        return isinstance(value, (bytes, bytearray))
    if branch.kind == "array":
        return isinstance(value, list)
    if branch.kind == "map":
        return isinstance(value, dict)
    return True


def _encode_primitive(name, value):
    return encode_primitive(name, value)


def encode_primitive(name, value):
    if name == "null":
        return b""
    if name == "boolean":
        return b"\x01" if value else b"\x00"
    if name in ("int", "long"):
        return encode_long(int(value))
    if name == "float":
        import struct

        return struct.pack("<f", value)
    if name == "double":
        import struct

        return struct.pack("<d", value)
    if name == "bytes":
        raw = bytes(value)
        return encode_long(len(raw)) + raw
    if name == "string":
        raw = str(value).encode("utf-8")
        return encode_long(len(raw)) + raw
    raise ValueError(f"unknown primitive {name!r}")


def _compress(codec, payload):
    if codec == NULL:
        return payload
    if codec == DEFLATE:
        compressor = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
        return compressor.compress(payload) + compressor.flush()
    if codec == BZIP2:
        return bz2.compress(payload)
    if codec == LZMA:
        compressor = lzma.LZMACompressor(
            format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2}]
        )
        return compressor.compress(payload) + compressor.flush()
    raise ValueError(f"unsupported codec {codec!r}")


def write_header(schema, codec=NULL, sync=None, metadata=None):
    if sync is None:
        sync = os.urandom(SYNC_LEN)
    schema_json = schema if isinstance(schema, str) else json.dumps(
        schema, separators=(",", ":")
    )
    meta = {"avro.schema": schema_json.encode("utf-8")}
    if codec != NULL:
        meta["avro.codec"] = codec
    if metadata:
        meta.update(metadata)
    out = bytearray(MAGIC)
    out += encode_long(len(meta))
    for key, value in meta.items():
        out += encode_primitive("string", key)
        out += encode_primitive("bytes", value)
    out += encode_long(0)
    out += sync
    return bytes(out), sync


def write_block(records, schema, sync, codec=NULL, explicit_size=True):
    if not hasattr(schema, "kind"):
        schema = _as_schema(schema)
    payload = b"".join(encode_value(schema, record) for record in records)
    body = _compress(codec, payload)
    out = bytearray()
    if len(records) == 0:
        out += encode_long(0)
    elif explicit_size:
        out += encode_long(-len(records))
        out += encode_long(len(body))
    else:
        out += encode_long(len(records))
    out += body
    out += sync
    return bytes(out)


def write_container(schema, blocks, codec=NULL, sync=None, explicit_size=True):
    parsed = _as_schema(schema)
    header, sync = write_header(schema, codec=codec, sync=sync)
    out = bytearray(header)
    for records in blocks:
        out += write_block(records, parsed, sync, codec, explicit_size)
    return bytes(out)
