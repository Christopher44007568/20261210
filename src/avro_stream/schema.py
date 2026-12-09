"""Avro schema parsing and stable field-identity bindings.

Schemas may change between blocks (concatenated containers carry their own
header and schema).  Field identity is assigned once and kept stable: the key
is the fully qualified record name plus the field name, so a field keeps its
binding across schema evolution and bindings are never re-bound to a
different field.
"""

import json

from .errors import AvroFormatError

PRIMITIVES = frozenset(
    {"null", "boolean", "int", "long", "float", "double", "bytes", "string"}
)


class Schema:
    __slots__ = ()
    kind = None


class Primitive(Schema):
    __slots__ = ("name",)
    kind = "primitive"

    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return f"Primitive({self.name!r})"


class Record(Schema):
    __slots__ = ("name", "namespace", "fields")
    kind = "record"

    def __init__(self, name, namespace, fields):
        self.name = name
        self.namespace = namespace
        self.fields = fields


class Field:
    __slots__ = ("name", "type")

    def __init__(self, name, field_type):
        self.name = name
        self.type = field_type


class Enum(Schema):
    __slots__ = ("name", "namespace", "symbols")
    kind = "enum"

    def __init__(self, name, namespace, symbols):
        self.name = name
        self.namespace = namespace
        self.symbols = symbols


class Array(Schema):
    __slots__ = ("items",)
    kind = "array"

    def __init__(self, items):
        self.items = items


class Map(Schema):
    __slots__ = ("values",)
    kind = "map"

    def __init__(self, values):
        self.values = values


class Union(Schema):
    __slots__ = ("branches",)
    kind = "union"

    def __init__(self, branches):
        self.branches = branches


class Fixed(Schema):
    __slots__ = ("name", "namespace", "size")
    kind = "fixed"

    def __init__(self, name, namespace, size):
        self.name = name
        self.namespace = namespace
        self.size = size


def _fullname(name, namespace):
    if "." in name or not namespace:
        return name
    return f"{namespace}.{name}"


class _Parser:
    def __init__(self):
        self.named = {}

    def parse(self, node, namespace=None):
        if isinstance(node, str):
            if node in PRIMITIVES:
                return Primitive(node)
            full = node if "." in node or not namespace else f"{namespace}.{node}"
            resolved = self.named.get(full)
            if resolved is None:
                resolved = self.named.get(node)
            if resolved is None:
                raise AvroFormatError(f"unknown type reference {node!r}")
            return resolved
        if isinstance(node, list):
            branches = [self.parse(branch, namespace) for branch in node]
            return Union(branches)
        if not isinstance(node, dict):
            raise AvroFormatError(f"invalid schema node {node!r}")

        type_name = node.get("type")
        if isinstance(type_name, dict) or isinstance(type_name, list):
            return self.parse(type_name, namespace)
        if type_name in PRIMITIVES:
            return Primitive(type_name)

        if type_name == "record":
            return self._record(node, namespace)
        if type_name == "enum":
            return self._enum(node, namespace)
        if type_name == "fixed":
            return self._fixed(node, namespace)
        if type_name == "array":
            return Array(self.parse(node["items"], namespace))
        if type_name == "map":
            return Map(self.parse(node["values"], namespace))
        if isinstance(type_name, str):
            return self.parse(type_name, namespace)
        raise AvroFormatError(f"invalid schema type {type_name!r}")

    def _record(self, node, namespace):
        ns = node.get("namespace", namespace)
        full = _fullname(node["name"], ns)
        if full in self.named:
            return self.named[full]
        record = Record(full, ns, [])
        self.named[full] = record
        fields = []
        for field in node.get("fields", []):
            fields.append(Field(field["name"], self.parse(field["type"], ns)))
        record.fields = fields
        return record

    def _enum(self, node, namespace):
        ns = node.get("namespace", namespace)
        full = _fullname(node["name"], ns)
        if full in self.named:
            return self.named[full]
        symbols = list(node["symbols"])
        enum = Enum(full, ns, symbols)
        self.named[full] = enum
        return enum

    def _fixed(self, node, namespace):
        ns = node.get("namespace", namespace)
        full = _fullname(node["name"], ns)
        if full in self.named:
            return self.named[full]
        size = int(node["size"])
        if size < 0:
            raise AvroFormatError("fixed size must be non-negative")
        fixed = Fixed(full, ns, size)
        self.named[full] = fixed
        return fixed


def parse_schema(schema_json):
    """Parse an Avro JSON schema (str/bytes/dict) into a Schema tree."""
    if isinstance(schema_json, (bytes, bytearray)):
        schema_json = schema_json.decode("utf-8")
    if isinstance(schema_json, str):
        schema_json = json.loads(schema_json)
    return _Parser().parse(schema_json)


class FieldBinder:
    """Assigns stable integer identities to record fields.

    A binding key is ``(record full name, field name)``.  Keys keep their id
    for the lifetime of the binder; ids are handed out once and never reused,
    so removing a field and later adding another field with a different
    qualified name cannot silently steal its identity.
    """

    def __init__(self):
        self._ids = {}
        self._next = 0

    def bind(self, record_fullname, field_name):
        key = (record_fullname, field_name)
        field_id = self._ids.get(key)
        if field_id is None:
            field_id = self._next
            self._next += 1
            self._ids[key] = field_id
        return field_id

    def bindings(self):
        return dict(self._ids)

    def __len__(self):
        return self._next
