"""Optional native acceleration loaded through ctypes.

If the shared object built by ``build.sh`` is present it is used for the hot
varint and sync-scan paths; otherwise every call falls back to the equivalent
pure-Python implementation, so the package always works.
"""

import ctypes
import os

from ..errors import AvroFormatError

_LIB = None


def _try_load():
    global _LIB
    path = os.path.join(os.path.dirname(__file__), "libavro_native.so")
    if not os.path.exists(path):
        return None
    try:
        lib = ctypes.CDLL(path)
    except OSError:
        return None

    lib.avro_read_long.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int64),
    ]
    lib.avro_read_long.restype = ctypes.c_int

    lib.avro_find_sync.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_size_t,
    ]
    lib.avro_find_sync.restype = ctypes.c_long

    lib.avro_scan_flat.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.avro_scan_flat.restype = ctypes.c_int

    lib.avro_decode_flat_block.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int64),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.avro_decode_flat_block.restype = ctypes.c_int
    _LIB = lib
    return lib


def native_available():
    if _LIB is None:
        _try_load()
    return _LIB is not None


def read_long(buf, pos):
    """Return (zigzag-decoded long, new pos) using native code."""
    if _LIB is None:
        _try_load()
    if _LIB is not None:
        value = ctypes.c_int64()
        view = bytes(buf[pos:]) if not isinstance(buf, (bytes, bytearray)) else buf
        handle = (ctypes.c_char * len(view)).from_buffer(view)
        try:
            step = _LIB.avro_read_long(
                ctypes.addressof(handle), len(view), ctypes.byref(value)
            )
        finally:
            del handle
        if step == -1:
            return None
        if step < 0:
            raise AvroFormatError("long encoding too long", pos)
        return value.value, pos + step
    return _py_read_long(buf, pos)


def _py_read_long(buf, pos):
    shift = 0
    result = 0
    length = len(buf)
    while True:
        if pos >= length:
            return None
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return (result >> 1) ^ -(result & 1), pos
        shift += 7


def find_sync(buf, sync, start=0):
    """Return absolute index of the sync marker, or -1 if absent."""
    if _LIB is None:
        _try_load()
    if _LIB is not None and len(buf) >= 16:
        handle = (ctypes.c_char * len(buf)).from_buffer(buf)
        try:
            return _LIB.avro_find_sync(
                ctypes.addressof(handle), len(buf), sync, start
            )
        finally:
            del handle
    return _py_find_sync(buf, sync, start)


def _py_find_sync(buf, sync, start):
    limit = len(buf) - len(sync)
    index = start
    while index <= limit:
        if buf[index] == sync[0] and bytes(buf[index:index + 16]) == sync:
            return index
        index += 1
    return -1


# Column kind codes shared with the C implementation.
COL_LONG = 0
COL_DOUBLE = 1
COL_FLOAT = 2
COL_BOOL = 3
COL_BYTES = 4
COL_STRING = 5


class FlatBlockResult:
    """Columnar output of a native flat-schema block decode."""

    __slots__ = (
        "record_count",
        "numeric",
        "numeric_stride",
        "var_offsets",
        "var_count",
        "payload",
        "column_kinds",
        "consumed",
    )

    def __init__(
        self,
        record_count,
        numeric,
        numeric_stride,
        var_offsets,
        var_count,
        payload,
        column_kinds,
        consumed,
    ):
        self.record_count = record_count
        self.numeric = numeric
        self.var_offsets = var_offsets
        self.var_count = var_count
        self.payload = payload
        self.column_kinds = column_kinds
        self.numeric_stride = numeric_stride
        self.consumed = consumed


def decode_flat_block(payload, column_kinds, record_count):
    """Decode a flat block natively; return None when the lib is unavailable."""
    if _LIB is None:
        _try_load()
    if _LIB is None:
        return None
    variable = (COL_BYTES, COL_STRING)
    numeric_stride = sum(1 for kind in column_kinds if kind not in variable)
    var_count = sum(1 for kind in column_kinds if kind in variable)
    numeric = (ctypes.c_int64 * (record_count * max(numeric_stride, 1)))()
    var_offsets = (
        ctypes.c_size_t * (record_count * max(var_count, 1) * 2)
    )()
    used = ctypes.c_size_t()
    handle = (ctypes.c_char * len(payload)).from_buffer(payload)
    kinds = bytes(column_kinds)
    try:
        rc = _LIB.avro_decode_flat_block(
            ctypes.addressof(handle),
            len(payload),
            kinds,
            len(column_kinds),
            record_count,
            numeric,
            len(numeric),
            var_offsets,
            len(var_offsets),
            ctypes.byref(used),
        )
    finally:
        del handle
    if rc != 0 or used.value != len(payload):
        raise AvroFormatError(
            f"native flat decode failed (rc={rc})", 0
        )
    return FlatBlockResult(
        record_count,
        numeric,
        numeric_stride,
        var_offsets,
        var_count,
        payload,
        column_kinds,
        used.value,
    )
