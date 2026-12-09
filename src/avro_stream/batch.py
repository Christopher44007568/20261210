"""Columnar batch returned by the native fast path."""

import struct

from .native.loader import (
    COL_BOOL,
    COL_BYTES,
    COL_DOUBLE,
    COL_FLOAT,
    COL_STRING,
)

_VARIABLE = (COL_BYTES, COL_STRING)

_DOUBLE = struct.Struct("<d")
_FLOAT = struct.Struct("<f")


class ColumnarBatch:
    """A block decoded into columns rather than per-record objects.

    Numeric/boolean columns live in one native int64 array indexed by
    ``row * numeric_stride + column_index``; string/bytes columns are
    described by (start, length) offset pairs into the block payload.
    Iterating or indexing the batch yields lightweight record views, while
    the column accessors let high-throughput consumers avoid per-record
    Python allocations entirely.
    """

    __slots__ = (
        "schema_name",
        "fields",
        "bindings",
        "result",
        "block_index",
        "base_offset",
        "_numeric_columns",
        "_var_columns",
    )

    def __init__(
        self, schema, binder, result, block_index, base_offset
    ):
        self.schema_name = schema.name
        self.fields = [field.name for field in schema.fields]
        self.bindings = [
            binder.bind(schema.name, field.name) for field in schema.fields
        ]
        self.result = result
        self.block_index = block_index
        self.base_offset = base_offset
        self._numeric_columns = [
            index
            for index, kind in enumerate(result.column_kinds)
            if kind not in _VARIABLE
        ]
        self._var_columns = [
            index
            for index, kind in enumerate(result.column_kinds)
            if kind in _VARIABLE
        ]

    def __len__(self):
        return self.result.record_count

    def column(self, field_name):
        """Return a materialized Python list for one field, in row order."""
        index = self.fields.index(field_name)
        kind = self.result.column_kinds[index]
        if kind in _VARIABLE:
            return self._bytes_column(index, kind)
        return self._numeric_column(index, kind)

    def _numeric_column(self, field_index, kind):
        numeric_index = self._numeric_columns.index(field_index)
        result = self.result
        out = []
        append = out.append
        for row in range(result.record_count):
            raw = result.numeric[
                row * result.numeric_stride + numeric_index
            ]
            if kind == COL_DOUBLE:
                append(_DOUBLE.unpack(struct.pack("<q", raw))[0])
            elif kind == COL_FLOAT:
                append(_FLOAT.unpack(struct.pack("<i", raw))[0])
            elif kind == COL_BOOL:
                append(bool(raw))
            else:
                append(raw)
        return out

    def _bytes_column(self, field_index, kind):
        var_index = self._var_columns.index(field_index)
        result = self.result
        payload = result.payload
        out = []
        append = out.append
        for row in range(result.record_count):
            pair = (row * result.var_count + var_index) * 2
            start = result.var_offsets[pair]
            length = result.var_offsets[pair + 1]
            raw = bytes(payload[start:start + length])
            append(raw.decode("utf-8") if kind == COL_STRING else raw)
        return out

    def to_records(self):
        """Materialize the batch into AvroRecord-compatible dicts."""
        columns = {
            name: self.column(name) for name in self.fields
        }
        return [
            {name: columns[name][row] for name in self.fields}
            for row in range(self.result.record_count)
        ]
