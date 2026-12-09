"""Detection and binding for the native flat-schema fast path.

A record schema is *flat* when every top-level field is a primitive scalar or
string/bytes (no nested record, array, map, union, enum, or fixed).  Such
blocks are decoded in one native call into columnar storage; anything more
complex uses the general recursive pure-Python decoder, which stays fully
correct for every Avro type.
"""

from ..schema import Primitive
from .loader import (
    COL_BOOL,
    COL_BYTES,
    COL_DOUBLE,
    COL_FLOAT,
    COL_LONG,
    COL_STRING,
)

_KIND_BY_PRIMITIVE = {
    "int": COL_LONG,
    "long": COL_LONG,
    "float": COL_FLOAT,
    "double": COL_DOUBLE,
    "boolean": COL_BOOL,
    "string": COL_STRING,
    "bytes": COL_BYTES,
}


def flat_columns(schema):
    """Return column kind codes, or None when the schema is not flat."""
    if schema.kind != "record":
        return None
    columns = []
    for field in schema.fields:
        node = field.type
        if not isinstance(node, Primitive) or node.name == "null":
            if isinstance(node, Primitive) and node.name == "null":
                return None
            return None
        kind = _KIND_BY_PRIMITIVE.get(node.name)
        if kind is None:
            return None
        columns.append(kind)
    return columns
