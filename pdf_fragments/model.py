"""Data model for discovered PDF objects and their reference graph."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = 1


def pdf_id(number: int, generation: int) -> str:
    """Canonical PDF indirect-object identity, e.g. ``"7 0"``."""

    return f"{number} {generation}"


@dataclass(frozen=True)
class Reference:
    """A single ``N G R`` indirect reference found in an object body.

    ``offset`` is the absolute file offset of the first digit of ``N``.
    References inside stream payloads are never collected: stream bytes are
    data and are skipped using the declared ``/Length``.
    """

    number: int
    generation: int
    offset: int

    @property
    def pdf_id(self) -> str:
        return pdf_id(self.number, self.generation)

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "generation": self.generation,
            "pdf_id": self.pdf_id,
            "offset": self.offset,
        }


@dataclass
class StreamInfo:
    """Verified extent of a stream object."""

    length_declared: int
    length_source: str  # "literal" | "indirect"
    length_ref: tuple[int, int] | None
    data_start: int  # first payload byte (after the EOL following ``stream``)
    data_end: int  # data_start + length_declared (exclusive)
    trailing_eol_bytes: int  # EOL consumed between payload and ``endstream``
    endstream_start: int
    endstream_end: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "length_declared": self.length_declared,
            "length_source": self.length_source,
            "length_ref": (
                None
                if self.length_ref is None
                else {"number": self.length_ref[0], "generation": self.length_ref[1],
                      "pdf_id": pdf_id(*self.length_ref)}
            ),
            "data_start": self.data_start,
            "data_end": self.data_end,
            "payload_bytes": self.length_declared,
            "trailing_eol_bytes": self.trailing_eol_bytes,
            "endstream_start": self.endstream_start,
            "endstream_end": self.endstream_end,
        }


@dataclass
class ObjectRecord:
    """One fully parsed and committed PDF object.

    Offset convention (all offsets are zero-based byte offsets into the input
    fragment, ranges are half-open ``[start, end)``):

    * ``start`` / ``header_start``: first digit of the object number;
    * ``header_end``: byte just after the ``obj`` keyword;
    * ``endobj_start`` / ``endobj_end``: span of the terminating ``endobj``;
    * ``end``: byte just after ``endobj`` (the object's full extent).

    ``seq`` is the stable 1-based discovery ordinal for this input. ``id`` is
    the corresponding stable local id ``obj-000001``; ``pdf_id`` is the
    document's own ``N G`` identity used by the reference graph.
    """

    seq: int
    number: int
    generation: int
    start: int
    end: int
    header_start: int
    header_end: int
    endobj_start: int
    endobj_end: int
    kind: str  # "stream" | "dict" | "object"
    references: list[Reference] = field(default_factory=list)
    stream: StreamInfo | None = None
    int_value: int | None = None

    @property
    def pdf_id(self) -> str:
        return pdf_id(self.number, self.generation)

    @property
    def stable_id(self) -> str:
        return f"obj-{self.seq:06d}"

    @property
    def extent_bytes(self) -> int:
        return self.end - self.start

    def to_dict(self, *, graph_resolution: dict[str, int] | None = None) -> dict[str, Any]:
        refs = []
        for ref in self.references:
            item = ref.to_dict()
            if graph_resolution is not None:
                item["target_seq"] = graph_resolution.get(ref.pdf_id)
            refs.append(item)
        return {
            "seq": self.seq,
            "id": self.stable_id,
            "pdf_id": self.pdf_id,
            "number": self.number,
            "generation": self.generation,
            "kind": self.kind,
            "start": self.start,
            "end": self.end,
            "range": [self.start, self.end],
            "extent_bytes": self.extent_bytes,
            "header_start": self.header_start,
            "header_end": self.header_end,
            "endobj_start": self.endobj_start,
            "endobj_end": self.endobj_end,
            "int_value": self.int_value,
            "stream": self.stream.to_dict() if self.stream is not None else None,
            "references": refs,
            "out_edges": [ref.pdf_id for ref in self.references],
        }


@dataclass
class Graph:
    nodes: list[str]
    edges: list[dict[str, Any]]
    adjacency: dict[str, list[str]]
    unresolved: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": self.nodes,
            "edge_count": len(self.edges),
            "unresolved_count": len(self.unresolved),
            "edges": self.edges,
            "adjacency": self.adjacency,
            "unresolved": self.unresolved,
        }


@dataclass
class ParseReport:
    input_name: str
    objects: list[ObjectRecord]
    graph: Graph
    stats: dict[str, Any]
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        seq_by_pdf_id: dict[str, int] = {}
        for record in self.objects:
            seq_by_pdf_id.setdefault(record.pdf_id, record.seq)
        return {
            "schema_version": self.schema_version,
            "tool": "pdf_fragments",
            "input": self.input_name,
            "object_count": len(self.objects),
            "stats": self.stats,
            "objects": [
                record.to_dict(graph_resolution=seq_by_pdf_id)
                for record in self.objects
            ],
            "graph": self.graph.to_dict(),
        }

    def to_ndjson(self) -> str:
        import json

        lines = [
            json.dumps(record.to_dict(), ensure_ascii=False, separators=(",", ":"))
            for record in self.objects
        ]
        return "\n".join(lines) + ("\n" if lines else "")
