"""Schema-driven value decoders producing records with field bindings."""

from .errors import AvroFormatError
from .primitives import Source
from .schema import (
    Array,
    Enum,
    Fixed,
    Map,
    Primitive,
    Record,
    Union,
)


class AvroRecord:
    """A decoded record.

    ``values`` follow the writer schema field order, while ``bindings`` are
    the stable integer identities assigned by the shared FieldBinder, in the
    same order.  A record behaves like a dict keyed by field name and also
    exposes positional access.
    """

    __slots__ = ("schema_name", "fields", "values", "bindings")

    def __init__(self, schema_name, fields, values, bindings):
        self.schema_name = schema_name
        self.fields = fields
        self.values = values
        self.bindings = bindings

    def __getitem__(self, key):
        if isinstance(key, int):
            return self.values[key]
        for index, name in enumerate(self.fields):
            if name == key:
                return self.values[index]
        raise KeyError(key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def to_dict(self):
        return {name: _plain(value) for name, value in zip(self.fields, self.values)}

    def __eq__(self, other):
        if isinstance(other, AvroRecord):
            return (
                self.schema_name == other.schema_name
                and self.fields == other.fields
                and self.values == other.values
                and self.bindings == other.bindings
            )
        if isinstance(other, dict):
            return self.to_dict() == other
        return NotImplemented

    def __repr__(self):
        body = ", ".join(
            f"{name}={value!r}" for name, value in zip(self.fields, self.values)
        )
        return f"AvroRecord({self.schema_name}, {body})"


def _plain(value):
    if isinstance(value, AvroRecord):
        return value.to_dict()
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def build_decoder(schema, binder):
    """Return ``decode(source)`` for a schema tree."""

    def make(node):
        kind = node.kind
        if kind == "primitive":
            return _primitive_reader(node.name)
        if kind == "record":
            return _record_reader(node)
        if kind == "enum":
            return _enum_reader(node)
        if kind == "array":
            read_item = make(node.items)
            return lambda src: _read_array(src, read_item)
        if kind == "map":
            read_value = make(node.values)
            return lambda src: _read_map(src, read_value)
        if kind == "union":
            branch_readers = [make(branch) for branch in node.branches]
            return lambda src: _read_union(src, node.branches, branch_readers)
        if kind == "fixed":
            return lambda src: bytes(src.read(node.size))
        raise AvroFormatError(f"cannot decode schema kind {kind!r}")

    def _record_reader(record_schema):
        field_names = [field.name for field in record_schema.fields]
        field_ids = [
            binder.bind(record_schema.name, field.name)
            for field in record_schema.fields
        ]
        field_readers = [make(field.type) for field in record_schema.fields]
        field_count = len(field_readers)
        record_name = record_schema.name

        def read_record(src):
            values = [None] * field_count
            for index in range(field_count):
                values[index] = field_readers[index](src)
            return AvroRecord(record_name, field_names, values, list(field_ids))

        return read_record

    return make(schema)


def _primitive_reader(name):
    if name == "null":
        return lambda src: None
    if name == "boolean":
        return Source.read_byte
    if name == "int":
        return Source.read_int
    if name == "long":
        return Source.read_long
    if name == "float":
        return Source.read_float
    if name == "double":
        return Source.read_double
    if name == "bytes":
        return Source.read_bytes
    if name == "string":
        return Source.read_string
    raise AvroFormatError(f"unknown primitive {name!r}")


def _enum_reader(enum_schema):
    symbols = enum_schema.symbols

    def read_enum(src):
        index = src.read_int()
        if index < 0 or index >= len(symbols):
            raise AvroFormatError(
                f"enum index {index} out of range for {enum_schema.name}",
                src.tell(),
            )
        return symbols[index]

    return read_enum


def _read_array(src, read_item):
    items = []
    while True:
        block_count = src.read_long()
        if block_count == 0:
            return items
        if block_count < 0:
            src.read_long()
            block_count = -block_count
        for _ in range(block_count):
            items.append(read_item(src))


def _read_map(src, read_value):
    result = {}
    while True:
        block_count = src.read_long()
        if block_count == 0:
            return result
        if block_count < 0:
            src.read_long()
            block_count = -block_count
        for _ in range(block_count):
            key = src.read_string()
            result[key] = read_value(src)


def _read_union(src, branches, branch_readers):
    index = src.read_long()
    if index < 0 or index >= len(branches):
        raise AvroFormatError(
            f"union branch index {index} out of range", src.tell()
        )
    return branch_readers[index](src)
