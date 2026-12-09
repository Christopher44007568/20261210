"""Lazy columnar records produced by the native flat fast path."""

import struct

from ..decoder import AvroRecord
from .loader import (
    COL_BOOL,
    COL_BYTES,
    COL_DOUBLE,
    COL_FLOAT,
    COL_STRING,
    decode_flat_block,
)

_DOUBLE = struct.Struct("<d")
_FLOAT = struct.Struct("<f")


class FlatRecord(AvroRecord):
    """An AvroRecord view over one row of a columnar native block."""

    __slots__ = ("_result", "_row", "_num_base", "_var_base", "_resolved")

    def __init__(self, schema_name, fields, bindings, result, row):
        super().__init__(schema_name, fields, [], bindings)
        self._result = result
        self._row = row
        self._num_base = row * result.numeric_stride
        self._var_base = row * result.var_count
        self._resolved = None

    def _materialize(self):
        if self._resolved is not None:
            return self._resolved
        result = self._result
        values = []
        num_index = self._num_base
        var_index = self._var_base
        payload = result.payload
        for kind in result.column_kinds:
            if kind in (COL_BYTES, COL_STRING):
                start = result.var_offsets[var_index * 2]
                length = result.var_offsets[var_index * 2 + 1]
                var_index += 1
                raw = bytes(payload[start:start + length])
                values.append(raw.decode("utf-8") if kind == COL_STRING else raw)
                continue
            raw = result.numeric[num_index]
            num_index += 1
            if kind == COL_DOUBLE:
                values.append(_DOUBLE.unpack(struct.pack("<q", raw))[0])
            elif kind == COL_FLOAT:
                values.append(_FLOAT.unpack(struct.pack("<i", raw))[0])
            elif kind == COL_BOOL:
                values.append(bool(raw))
            else:
                values.append(raw)
        self._resolved = values
        self.values = values
        return values

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._materialize()[key]
        for index, name in enumerate(self.fields):
            if name == key:
                return self._materialize()[index]
        raise KeyError(key)

    def to_dict(self):
        from ..decoder import _plain

        return {
            name: _plain(value)
            for name, value in zip(self.fields, self._materialize())
        }


def decode_flat_records(schema, binder, payload, record_count):
    """Decode a flat block natively into lazy FlatRecord objects."""
    from .flat import flat_columns

    columns = flat_columns(schema)
    if columns is None:
        return None
    result = decode_flat_block(payload, columns, record_count)
    if result is None:
        return None
    field_names = [field.name for field in schema.fields]
    field_ids = [binder.bind(schema.name, field.name) for field in schema.fields]
    records = []
    for row in range(record_count):
        records.append(
            FlatRecord(schema.name, field_names, list(field_ids), result, row)
        )
    return records
