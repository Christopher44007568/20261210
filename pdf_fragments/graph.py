"""Reference-graph construction.

Edges are taken only from explicit ``N G R`` tokens that the lexical scanner
found in object structure. Missing targets are reported as unresolved rather
than repaired or guessed.
"""

from __future__ import annotations

from .model import Graph, ObjectRecord, pdf_id


def build_graph(objects: list[ObjectRecord]) -> Graph:
    nodes: list[str] = []
    node_set: set[str] = set()
    for record in objects:
        identity = record.pdf_id
        if identity not in node_set:
            node_set.add(identity)
            nodes.append(identity)

    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    edges: list[dict] = []
    unresolved: list[dict] = []

    for record in objects:
        source = record.pdf_id
        for ref in record.references:
            target = ref.pdf_id
            resolved = target in node_set
            edge = {
                "from": source,
                "from_seq": record.seq,
                "to": target,
                "offset": ref.offset,
                "resolved": resolved,
            }
            edges.append(edge)
            if resolved:
                if target not in adjacency[source]:
                    adjacency[source].append(target)
            else:
                unresolved.append(edge)

    return Graph(
        nodes=nodes,
        edges=edges,
        adjacency=adjacency,
        unresolved=unresolved,
    )


def edge_pairs(graph: Graph) -> list[tuple[str, str]]:
    """Return the canonical ordered ``(from_pdf_id, to_pdf_id)`` edge list."""

    return [(edge["from"], edge["to"]) for edge in graph.edges]


def graph_fingerprint(objects: list[ObjectRecord]) -> tuple[int, list[tuple[str, str]]]:
    """Compact deterministic signature used by tests and reviewers."""

    graph = build_graph(objects)
    return len(objects), edge_pairs(graph)
