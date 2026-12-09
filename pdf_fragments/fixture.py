"""Deterministic synthetic PDF-fragment fixtures.

The builder tracks exact byte offsets while emitting, so tests can compare the
parser's ranges and graph against ground truth. It encodes every trap from the
task: prose noise, header-like bytes inside stream payloads, corrupted xref
text with wrong offsets, dangling references and optional length corruption.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Sequence

PROSE_SAMPLE = (
    "网络抓包片段夹杂正文：这一段是普通文本，不是 PDF 对象。\n"
    "A note in the stream capture: the sequence 888 0 obj appears as prose only.\n"
    "正文里的样子货 889 0 obj 后面紧跟中文，同样不得当成对象。\n"
    "偏移、索引与引用都以真实对象头为准，正文里的样子货不得被提交。\n"
)

FAKE_HEADER_BLOCK = (
    b"999 0 obj\n<< /Fake true /Length 0 >>\nstream\nnot a real stream\nendstream\nendobj\n"
    b"777 1 obj\n<< /Fake 1 >>\n(endobj inside a literal-looking payload)\nendobj\n"
    b"3 0 obj\n<< /ThisIsFake true >>\nendobj\n"
)


@dataclass
class BuiltObject:
    seq: int
    number: int
    generation: int
    start: int
    end: int
    header_end: int
    endobj_start: int
    endobj_end: int
    kind: str
    length_declared: int | None = None
    data_start: int | None = None
    data_end: int | None = None
    endstream_start: int | None = None
    refs: list[tuple[int, int]] = field(default_factory=list)

    @property
    def pdf_id(self) -> str:
        return f"{self.number} {self.generation}"


@dataclass
class BuiltFragment:
    data: bytes
    objects: list[BuiltObject]
    expected_edges: list[tuple[str, str]]
    expected_unresolved: list[tuple[str, str]]


class FragmentBuilder:
    """Accumulates bytes and records the exact spans of emitted objects."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []
        self.pos = 0
        self.objects: list[BuiltObject] = []
        self._seq = 0
        self.expected_edges: list[tuple[str, str]] = []
        self.expected_unresolved: list[tuple[str, str]] = []

    def add(self, data: bytes) -> int:
        start = self.pos
        self._parts.append(bytes(data))
        self.pos += len(data)
        return start

    def add_prose(self, text: str = PROSE_SAMPLE) -> int:
        return self.add(text.encode("utf-8"))

    def _record_refs(self, source: BuiltObject, ref_pairs: Sequence[tuple[int, int]]) -> None:
        for number, generation in ref_pairs:
            target = f"{number} {generation}"
            edge = (source.pdf_id, target)
            self.expected_edges.append(edge)

    def add_dict_object(
        self,
        number: int,
        dict_entries: bytes,
        *,
        generation: int = 0,
        refs: Sequence[tuple[int, int]] = (),
        prefix: bytes = b"\n",
        suffix: bytes = b"\n",
    ) -> BuiltObject:
        self.add(prefix)
        start = self.pos
        header = f"{number} {generation} obj".encode("ascii")
        self.add(header)
        header_end = self.pos
        self.add(b"\n<< ")
        self.add(dict_entries)
        self.add(b" >>\nendobj")
        endobj_start = self.pos - len(b"endobj")
        endobj_end = self.pos
        self.add(suffix)
        self._seq += 1
        built = BuiltObject(
            seq=self._seq,
            number=number,
            generation=generation,
            start=start,
            end=endobj_end,
            header_end=header_end,
            endobj_start=endobj_start,
            endobj_end=endobj_end,
            kind="dict",
            refs=list(refs),
        )
        self.objects.append(built)
        self._record_refs(built, refs)
        return built

    def add_integer_object(
        self, number: int, value: int, *, generation: int = 0, suffix: bytes = b"\n"
    ) -> BuiltObject:
        self.add(b"\n")
        start = self.pos
        self.add(f"{number} {generation} obj\n".encode("ascii"))
        self.add(f"{value}\n".encode("ascii"))
        self.add(b"endobj")
        endobj_start = self.pos - len(b"endobj")
        endobj_end = self.pos
        self.add(suffix)
        self._seq += 1
        built = BuiltObject(
            seq=self._seq, number=number, generation=generation, start=start,
            end=endobj_end, header_end=start + len(f"{number} {generation} obj"),
            endobj_start=endobj_start, endobj_end=endobj_end, kind="object",
        )
        self.objects.append(built)
        return built

    def add_stream_object(
        self,
        number: int,
        stream: bytes,
        dict_entries: bytes = b"",
        *,
        generation: int = 0,
        refs: Sequence[tuple[int, int]] = (),
        length_override: int | None = None,
        prefix: bytes = b"\n",
        suffix: bytes = b"\n",
        extra_trailing_eol: bool = False,
    ) -> BuiltObject:
        """Emit a stream object with canonical ``stream\\n`` framing.

        ``length_override`` corrupts the declared /Length without changing the
        emitted payload (used by mismatch tests).
        """
        self.add(prefix)
        start = self.pos
        header = f"{number} {generation} obj".encode("ascii")
        self.add(header)
        header_end = self.pos
        declared = len(stream) if length_override is None else length_override
        self.add(b"\n<< ")
        if dict_entries:
            self.add(dict_entries)
            self.add(b" ")
        self.add(f"/Length {declared}".encode("ascii"))
        self.add(b" >>\nstream\n")
        data_start = self.pos
        self.add(stream)
        data_end = self.pos
        self.add(b"\n")
        if extra_trailing_eol:
            self.add(b"\n")
        endstream_start = self.pos
        self.add(b"endstream\nendobj")
        endobj_start = self.pos - len(b"endobj")
        endobj_end = self.pos
        self.add(suffix)
        self._seq += 1
        built = BuiltObject(
            seq=self._seq,
            number=number,
            generation=generation,
            start=start,
            end=endobj_end,
            header_end=header_end,
            endobj_start=endobj_start,
            endobj_end=endobj_end,
            kind="stream",
            length_declared=declared,
            data_start=data_start,
            data_end=data_end,
            endstream_start=endstream_start,
            refs=list(refs),
        )
        self.objects.append(built)
        self._record_refs(built, refs)
        return built

    def add_corrupted_xref(self, size: int = 10) -> None:
        lines = [b"xref", f"0 {size}".encode("ascii")]
        lines.append(b"0000000000 65535 f ")
        for index in range(1, size):
            # Deliberately wrong offsets: corrupted index must be ignored.
            lines.append(f"{(index * 137 + 11) % 9999999:010d} 00000 n ".encode("ascii"))
        lines.append(b"trailer")
        lines.append(f"<< /Size {size} /Root 1 0 R >>".encode("ascii"))
        self.add(b"\n".join(lines) + b"\n")

    def bytes(self) -> bytes:
        return b"".join(self._parts)

    def build(self) -> BuiltFragment:
        data = self.bytes()
        present = {(obj.number, obj.generation) for obj in self.objects}
        unresolved: list[tuple[str, str]] = []
        for source_id, target_id in self.expected_edges:
            number_text, generation_text = target_id.split()
            pair = (int(number_text), int(generation_text))
            if pair not in present and (source_id, target_id) not in unresolved:
                unresolved.append((source_id, target_id))
        return BuiltFragment(
            data=data,
            objects=list(self.objects),
            expected_edges=list(self.expected_edges),
            expected_unresolved=unresolved,
        )


def make_fake_payload(target_size: int, seed: int = 20261210) -> bytes:
    """Deterministic stream payload riddled with lookalike object headers."""
    block = (
        FAKE_HEADER_BLOCK
        + f"payload-line-{seed % 97}-{{i}}-".encode("ascii")
        + bytes((i * 31 + seed) & 0xFF for i in range(256))
        + b"\n"
    )
    if target_size <= len(block):
        return block[:target_size]
    repeats = (target_size + len(block) - 1) // len(block)
    return (block * repeats)[:target_size]


def build_adversarial_fragment() -> BuiltFragment:
    """The canonical success fixture covering every required trap."""
    builder = FragmentBuilder()
    builder.add(b"%!PDF-fragment-capture (network dump, not a real header)\n")
    builder.add_prose()

    builder.add_dict_object(
        1,
        b"/Type /Catalog /Pages 2 0 R /Lang (zh-CN)",
        refs=[(2, 0)],
    )
    builder.add_prose("正文噪声：目录对象之后是页树，偏移不要信损坏的 xref。\n")

    builder.add_dict_object(
        2,
        b"/Type /Pages /Kids [3 0 R 4 0 R] /Count 2",
        refs=[(3, 0), (4, 0)],
    )

    builder.add_dict_object(
        3,
        b"/Type /Page /Parent 2 0 R /Contents 5 0 R /MediaBox [0 0 612 792]",
        refs=[(2, 0), (5, 0)],
    )

    builder.add_dict_object(
        4,
        b"/Type /Page /Parent 2 0 R /Contents 6 0 R",
        refs=[(2, 0), (6, 0)],
    )

    stream5 = make_fake_payload(4096, seed=1)
    builder.add_stream_object(
        5,
        stream5,
        b"/Type /Contents /Filter /FlateDecode",
        refs=[],
    )

    stream6 = make_fake_payload(8192, seed=2)
    builder.add_stream_object(
        6,
        stream6,
        b"/Type /Contents",
        refs=[],
    )

    builder.add_integer_object(7, 1234)

    xref_stream = make_fake_payload(2048, seed=3)
    builder.add_stream_object(
        8,
        xref_stream,
        b"/Type /XRef /Size 9 /Root 1 0 R /W [1 4 2] /Index [0 9]",
        refs=[(1, 0)],
    )

    # Object 9 references an object that is absent from this fragment: the
    # graph must record it as unresolved instead of inventing a target.
    builder.add_dict_object(
        9,
        b"/Type /Annot /Subtype /Text /Contents (see missing) /Cite 99 0 R",
        refs=[(99, 0)],
    )

    builder.add_prose("结尾正文：以下是损坏索引，其中偏移全部不可信。\n")
    builder.add_corrupted_xref(size=10)
    builder.add(b"%%EOF\n")
    return builder.build()


def build_length_mismatch_fragment(kind: str = "value") -> tuple[bytes, int, int, int]:
    """Build a fragment whose stream length is inconsistent.

    ``kind``:
    * ``value`` -- declared Length is wrong by +7 while bytes are intact;
    * ``truncate`` -- payload is cut short but Length stays original;
    * ``extra`` -- extra bytes are inserted before endstream.

    Returns ``(data, object_number, declared, actual_payload_hint)``.
    """
    builder = FragmentBuilder()
    builder.add_prose("length corruption fixture\n")
    payload = make_fake_payload(2048, seed=11)
    if kind == "value":
        built = builder.add_stream_object(
            3, payload, b"/Type /Contents", length_override=len(payload) + 7
        )
        return builder.bytes(), 3, len(payload) + 7, len(payload)
    if kind == "truncate":
        cut = payload[:1024]
        built = builder.add_stream_object(
            3, cut, b"/Type /Contents", length_override=len(payload)
        )
        return builder.bytes(), 3, len(payload), len(cut)
    if kind == "extra":
        tampered = payload + b"EXTRA-BYTES-THAT-DO-NOT-BELONG"
        built = builder.add_stream_object(
            3, tampered, b"/Type /Contents", length_override=len(payload)
        )
        return builder.bytes(), 3, len(payload), len(tampered)
    raise ValueError(f"unknown mismatch kind: {kind}")


def write_large_fragment(
    path: str | os.PathLike[str],
    *,
    total_mb: float = 128.0,
    object_count: int = 4000,
    big_stream_mb: float = 16.0,
    seed: int = 20261210,
) -> dict:
    """Write a large adversarial fragment and return its build manifest."""
    builder = FragmentBuilder()
    builder.add(b"% large synthetic PDF fragment for throughput/memory checks\n")
    builder.add_dict_object(
        1, b"/Type /Catalog /Pages 2 0 R", refs=[(2, 0)], prefix=b"", suffix=b"\n"
    )
    builder.add_dict_object(
        2, b"/Type /Pages /Kids [3 0 R] /Count 1", refs=[(3, 0)], prefix=b"", suffix=b"\n"
    )

    big_size = int(big_stream_mb * 1024 * 1024)
    builder.add_stream_object(
        3,
        make_fake_payload(big_size, seed=seed),
        b"/Type /Contents /Big 1",
        prefix=b"",
        suffix=b"\n",
    )

    target_total = int(total_mb * 1024 * 1024)
    remaining_objects = max(1, object_count - 3)
    per_stream = max(2048, (target_total - builder.pos) // remaining_objects)
    for index in range(remaining_objects):
        number = 100 + index
        payload = make_fake_payload(per_stream, seed=seed + index)
        builder.add_stream_object(
            number,
            payload,
            b"/Type /Contents",
            prefix=b"",
            suffix=b"\n",
        )
        if builder.pos >= target_total:
            break

    builder.add_corrupted_xref(size=16)
    builder.add(b"%%EOF\n")
    data = builder.bytes()
    with open(path, "wb") as handle:
        handle.write(data)
    largest = max(obj.end - obj.start for obj in builder.objects)
    largest_stream = max(
        (obj.length_declared or 0) for obj in builder.objects if obj.kind == "stream"
    )
    return {
        "path": os.fspath(path),
        "bytes": len(data),
        "object_count": len(builder.objects),
        "largest_object_extent": largest,
        "largest_stream_length": largest_stream,
    }
