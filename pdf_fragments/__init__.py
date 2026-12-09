"""pdf_fragments: streaming parser for network-captured PDF fragments.

Public entry points:

* :func:`parse_file` -- parse a path with bounded chunked reads;
* :func:`parse_stream` -- parse any binary file-like object;
* :func:`parse_chunks` -- parse an iterable of network byte chunks;
* :func:`iter_objects` -- yield committed :class:`ObjectRecord` instances;
* :class:`Parser` -- stateful streaming parser.

Every object record carries a stable discovery ``seq``/``id``, the PDF
``N G`` identity, half-open ``[start, end)`` byte offsets and its explicit
``N G R`` references. Stream extents follow declared ``/Length``; a length
mismatch raises :class:`~pdf_fragments.errors.StreamLengthMismatch`.
"""

from __future__ import annotations

from .errors import (
    ObjectHeaderError,
    PdfFragmentError,
    StreamLengthMismatch,
    TruncatedFragment,
    UnsupportedLength,
)
from .graph import build_graph, edge_pairs, graph_fingerprint
from .model import Graph, ObjectRecord, ParseReport, Reference, StreamInfo
from .scanner import Parser, iter_objects, parse_chunks, parse_file, parse_stream

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "parse_file",
    "parse_stream",
    "parse_chunks",
    "iter_objects",
    "Parser",
    "ParseReport",
    "ObjectRecord",
    "Reference",
    "StreamInfo",
    "Graph",
    "build_graph",
    "edge_pairs",
    "graph_fingerprint",
    "PdfFragmentError",
    "ObjectHeaderError",
    "StreamLengthMismatch",
    "TruncatedFragment",
    "UnsupportedLength",
]
