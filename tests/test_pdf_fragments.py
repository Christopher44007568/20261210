"""Acceptance tests for the streaming PDF-fragment parser.

Run:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pdf_fragments import (  # noqa: E402
    Parser,
    StreamLengthMismatch,
    build_graph,
    parse_chunks,
    parse_file,
    parse_stream,
)
from pdf_fragments.fixture import (  # noqa: E402
    build_adversarial_fragment,
    build_length_mismatch_fragment,
    make_fake_payload,
)
from pdf_fragments.window import DEFAULT_BLOCK_SIZE  # noqa: E402


def parse_bytes(data: bytes, block_size: int = 4096):
    return parse_stream(io.BytesIO(data), input_name="<bytes>", block_size=block_size)


def edge_pairs(report) -> list[tuple[str, str]]:
    return [(edge["from"], edge["to"]) for edge in report.graph.edges]


class AdversarialFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture = build_adversarial_fragment()
        cls.report = parse_bytes(cls.fixture.data, block_size=4096)

    def test_object_count_and_stable_sequence(self) -> None:
        self.assertEqual(len(self.report.objects), len(self.fixture.objects))
        self.assertEqual(
            [record.seq for record in self.report.objects],
            list(range(1, len(self.fixture.objects) + 1)),
        )
        self.assertEqual(
            [record.stable_id for record in self.report.objects],
            [f"obj-{index:06d}" for index in range(1, len(self.fixture.objects) + 1)],
        )

    def test_offsets_match_ground_truth(self) -> None:
        for actual, expected in zip(self.report.objects, self.fixture.objects):
            self.assertEqual(actual.number, expected.number)
            self.assertEqual(actual.generation, expected.generation)
            self.assertEqual(actual.start, expected.start, f"start obj {expected.pdf_id}")
            self.assertEqual(actual.end, expected.end, f"end obj {expected.pdf_id}")
            self.assertEqual(
                actual.header_end, expected.header_end, f"header_end {expected.pdf_id}"
            )
            self.assertEqual(
                actual.endobj_start, expected.endobj_start, f"endobj_start {expected.pdf_id}"
            )
            self.assertEqual(
                actual.endobj_end, expected.endobj_end, f"endobj_end {expected.pdf_id}"
            )
            raw = self.fixture.data
            self.assertEqual(
                raw[actual.start : actual.start + len(f"{actual.number} {actual.generation} obj")],
                f"{actual.number} {actual.generation} obj".encode(),
            )
            self.assertEqual(raw[actual.end - 6 : actual.end], b"endobj")
            if expected.kind == "stream":
                self.assertIsNotNone(actual.stream)
                self.assertEqual(actual.stream.data_start, expected.data_start)
                self.assertEqual(actual.stream.data_end, expected.data_end)
                self.assertEqual(actual.stream.endstream_start, expected.endstream_start)
                self.assertEqual(
                    actual.stream.length_declared, expected.length_declared
                )

    def test_reference_graph_matches_exactly(self) -> None:
        self.assertEqual(edge_pairs(self.report), self.fixture.expected_edges)
        self.assertEqual(
            [(edge["from"], edge["to"]) for edge in self.report.graph.unresolved],
            self.fixture.expected_unresolved,
        )
        # The corrupted xref trailer's /Root ref must not appear: it is not an
        # indirect object and indexes are never used.
        all_targets = {edge["to"] for edge in self.report.graph.edges}
        self.assertNotIn("1 0", {
            edge["from"] for edge in self.report.graph.edges if edge["from"] == "trailer"
        })
        self.assertIn("99 0", all_targets)

    def test_fake_headers_remain_inside_streams(self) -> None:
        pdf_ids = {record.pdf_id for record in self.report.objects}
        for decoy in ("999 0", "777 1", "888 0", "889 0", "500 0"):
            self.assertNotIn(decoy, pdf_ids, f"decoy header {decoy} was promoted")
        stream_intervals = [
            (record.stream.data_start, record.stream.data_end)
            for record in self.report.objects
            if record.stream is not None
        ]
        for record in self.report.objects:
            for start, end in stream_intervals:
                if record.stream is not None and start == record.stream.data_start:
                    continue
                self.assertFalse(
                    start <= record.start < end,
                    f"object {record.pdf_id} header at {record.start} lies inside "
                    f"another stream [{start},{end})",
                )
        # Every planted fake header block is physically inside its stream span.
        for record in self.report.objects:
            if record.stream is None or record.number not in (5, 6, 8):
                continue
            segment = self.fixture.data[
                record.stream.data_start : record.stream.data_end
            ]
            self.assertIn(b"obj", segment)

    def test_graph_invariant_under_chunking(self) -> None:
        baseline = graph_fingerprint(self.report.objects)
        for chunk_size in (1, 2, 3, 7, 64, 4096):
            chunks = [
                self.fixture.data[i : i + chunk_size]
                for i in range(0, len(self.fixture.data), chunk_size)
            ]
            report = parse_chunks(chunks, block_size=128)
            self.assertEqual(
                graph_fingerprint(report.objects),
                baseline,
                f"graph changed with chunk size {chunk_size}",
            )
            self.assertEqual(
                [(r.start, r.end) for r in report.objects],
                [(r.start, r.end) for r in self.report.objects],
            )

    def test_random_chunk_splits(self) -> None:
        import random

        rng = random.Random(424242)
        data = self.fixture.data
        chunks = []
        index = 0
        while index < len(data):
            size = rng.choice([1, 1, 2, 5, 13, 64, 257, 1000])
            chunks.append(data[index : index + size])
            index += size
        report = parse_chunks(chunks)
        self.assertEqual(graph_fingerprint(report.objects), graph_fingerprint(self.report.objects))

    def test_output_is_deterministic(self) -> None:
        first = parse_bytes(self.fixture.data).to_dict()
        second = parse_bytes(self.fixture.data).to_dict()
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))


def graph_fingerprint(objects):
    graph = build_graph(objects)
    return len(objects), [(edge["from"], edge["to"]) for edge in graph.edges]


class LengthMismatchTests(unittest.TestCase):
    def _assert_mismatch(self, kind: str) -> None:
        data, number, declared, actual_hint = build_length_mismatch_fragment(kind)
        with self.assertRaises(StreamLengthMismatch) as context:
            parse_bytes(data)
        error = context.exception
        self.assertEqual(error.code, "STREAM_LENGTH_MISMATCH")
        self.assertEqual(error.object_id, f"{number} 0")
        self.assertEqual(error.details["declared"], declared)
        self.assertIn(str(declared), str(error))

    def test_wrong_declared_value(self) -> None:
        self._assert_mismatch("value")

    def test_truncated_payload(self) -> None:
        data, _number, declared, cut = build_length_mismatch_fragment("truncate")
        with self.assertRaises(StreamLengthMismatch) as context:
            parse_bytes(data)
        error = context.exception
        self.assertEqual(error.details["reason"], "truncated")
        self.assertEqual(error.details["declared"], declared)
        self.assertLess(error.details["actual"], declared)

    def test_extra_bytes_before_endstream(self) -> None:
        self._assert_mismatch("extra")

    def test_cli_reports_error_and_writes_no_report(self) -> None:
        data, _number, _declared, _hint = build_length_mismatch_fragment("value")
        with tempfile.TemporaryDirectory() as directory:
            fixture_path = Path(directory) / "bad.pdf"
            output_path = Path(directory) / "report.json"
            fixture_path.write_bytes(data)
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pdf_fragments",
                    str(fixture_path),
                    "--output",
                    str(output_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 1, completed.stderr)
            self.assertIn("STREAM_LENGTH_MISMATCH", completed.stderr)
            self.assertIn("3 0", completed.stderr)
            self.assertFalse(output_path.exists(), "failed parse must not commit a report")


class CliTests(unittest.TestCase):
    def test_cli_json_and_ndjson(self) -> None:
        fixture = build_adversarial_fragment()
        with tempfile.TemporaryDirectory() as directory:
            fixture_path = Path(directory) / "frag.bin"
            report_path = Path(directory) / "report.json"
            fixture_path.write_bytes(fixture.data)
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pdf_fragments",
                    str(fixture_path),
                    "--output",
                    str(report_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["object_count"], len(fixture.objects))
            self.assertEqual(len(report["graph"]["edges"]), len(fixture.expected_edges))

            ndjson = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pdf_fragments",
                    str(fixture_path),
                    "--format",
                    "ndjson",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ndjson.returncode, 0, ndjson.stderr)
            lines = [line for line in ndjson.stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), len(fixture.objects))
            for line in lines:
                json.loads(line)

    def test_selftest_command(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-m", "pdf_fragments", "--selftest"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("selftest OK", completed.stdout)


class LexicalReferenceTests(unittest.TestCase):
    def test_refs_inside_strings_comments_and_hex_are_ignored(self) -> None:
        data = (
            b"1 0 obj\n"
            b"<< /A (12 0 R inside a literal string) "
            b"/B <34342052> "
            b"/C [(11 0 R in nested (parens))] "
            b"/D [8 0 R] /E 9 0 R >>\n"
            b"% 7 0 R in a comment\n"
            b"endobj\n"
            b"2 0 obj\n<< /Parent 1 0 R >>\nendobj\n"
        )
        report = parse_bytes(data, block_size=16)
        self.assertEqual([record.pdf_id for record in report.objects], ["1 0", "2 0"])
        edges = edge_pairs(report)
        self.assertEqual(edges, [("1 0", "8 0"), ("1 0", "9 0"), ("2 0", "1 0")])

    def test_indirect_length_resolved_from_prior_integer_object(self) -> None:
        payload = make_fake_payload(512, seed=5)
        data = (
            b"7 0 obj\n512\nendobj\n"
            b"3 0 obj\n<< /Length 7 0 R /Type /Contents >>\n"
            b"stream\n" + payload + b"\nendstream\nendobj\n"
        )
        report = parse_bytes(data, block_size=128)
        by_id = {record.pdf_id: record for record in report.objects}
        stream_record = by_id["3 0"]
        self.assertEqual(stream_record.kind, "stream")
        self.assertEqual(stream_record.stream.length_declared, 512)
        self.assertEqual(stream_record.stream.length_source, "indirect")
        self.assertIn(("3 0", "7 0"), edge_pairs(report))

    def test_integer_object_value_captured(self) -> None:
        report = parse_bytes(b"42 0 obj\n-? no; 777\nendobj\n", block_size=8)
        # The malformed-ish body still terminates; the standalone value is 777.
        self.assertEqual(len(report.objects), 1)
        self.assertEqual(report.objects[0].int_value, 777)


class TransactionAndStreamingTests(unittest.TestCase):
    def test_objects_commit_one_by_one_before_later_failure(self) -> None:
        good = build_adversarial_fragment()
        bad_data, _n, _d, _h = build_length_mismatch_fragment("value")
        combined = good.data + b"\n" + bad_data
        parser = Parser(io.BytesIO(combined), block_size=256)
        committed: list[int] = []
        with self.assertRaises(StreamLengthMismatch):
            for record in parser.objects():
                committed.append(record.seq)
        self.assertEqual(committed, list(range(1, len(good.objects) + 1)))

    def test_reads_are_bounded_and_window_stays_small(self) -> None:
        data = build_adversarial_fragment().data
        block_size = 4096
        max_reads: list[int] = []

        class TrackingSource(io.BytesIO):
            def read(self, size: int = -1):  # type: ignore[override]
                max_reads.append(size)
                return super().read(size)

        report = parse_stream(TrackingSource(data), block_size=block_size)
        self.assertTrue(max_reads)
        self.assertTrue(all(size == block_size for size in max_reads if size is not None and size > 0))
        self.assertEqual(report.stats["bytes_read"], len(data))
        # Rolling window must not grow with the document.
        self.assertLess(report.stats["max_window_bytes"], len(data))
        self.assertLessEqual(report.stats["max_window_bytes"], block_size * 2 + 4096)

    def test_parse_file_api(self) -> None:
        fixture = build_adversarial_fragment()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frag.pdf"
            path.write_bytes(fixture.data)
            report = parse_file(path, block_size=1024)
            self.assertEqual(len(report.objects), len(fixture.objects))
            self.assertEqual(edge_pairs(report), fixture.expected_edges)


class BenchmarkHarnessTests(unittest.TestCase):
    def test_benchmark_runs_and_passes_small_budget(self) -> None:
        from pdf_fragments.benchmark import run_benchmark

        result = run_benchmark(
            size_mb=4.0,
            object_count=120,
            big_stream_mb=1.0,
            as_json=False,
        )
        self.assertGreaterEqual(result["best_throughput_mib_s"], 80.0)
        self.assertTrue(result["resource_budget_passed"], result)
        self.assertTrue(result["thresholds_passed"], result)


class FramingEdgeCaseTests(unittest.TestCase):
    def test_crlf_and_missing_trailing_eol_and_empty_stream(self) -> None:
        payload = b"line1\r\nline2\r\n9 0 obj fake\r\n"
        data = (
            b"1 0 obj\r\n<< /Type /Catalog /Pages 2 0 R >>\r\nendobj\r\n"
            b"2 0 obj\r\n<< /Length 0 >>\r\nstream\r\nendstream\r\nendobj\r\n"
            b"3 0 obj\r\n<< /Length " + str(len(payload)).encode() + b" >>\r\n"
            b"stream\r\n" + payload + b"endstream\r\nendobj\r\n"
        )
        report = parse_bytes(data, block_size=32)
        self.assertEqual([r.pdf_id for r in report.objects], ["1 0", "2 0", "3 0"])
        empty = report.objects[1].stream
        self.assertEqual(empty.length_declared, 0)
        self.assertEqual(empty.data_start, empty.data_end)
        stream3 = report.objects[2].stream
        self.assertEqual(stream3.length_declared, len(payload))
        self.assertEqual(
            data[stream3.data_start : stream3.data_end], payload
        )
        # The fake header inside the CRLF payload must not become an object.
        self.assertNotIn("9 0", {r.pdf_id for r in report.objects})

    def test_header_with_exotic_whitespace(self) -> None:
        data = b"11\t2\x00obj\n<< /X 12 3 R >>\nendobj\n"
        report = parse_bytes(data, block_size=8)
        self.assertEqual(len(report.objects), 1)
        record = report.objects[0]
        self.assertEqual((record.number, record.generation), (11, 2))
        self.assertEqual(edge_pairs(report), [("11 2", "12 3")])

    def test_stdin_cli(self) -> None:
        fixture = build_adversarial_fragment()
        completed = subprocess.run(
            [sys.executable, "-m", "pdf_fragments", "-", "--format", "ndjson"],
            cwd=ROOT,
            input=fixture.data,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), len(fixture.objects))

    def test_json_report_contract_fields(self) -> None:
        report = parse_bytes(build_adversarial_fragment().data)
        payload = report.to_dict()
        for key in (
            "schema_version", "tool", "object_count", "stats", "objects", "graph",
        ):
            self.assertIn(key, payload)
        obj = payload["objects"][0]
        for key in (
            "seq", "id", "pdf_id", "start", "end", "range", "header_start",
            "header_end", "endobj_start", "endobj_end", "kind", "references",
            "out_edges", "stream",
        ):
            self.assertIn(key, obj)
        graph = payload["graph"]
        for key in ("nodes", "edges", "adjacency", "unresolved", "edge_count"):
            self.assertIn(key, graph)

    def test_duplicate_pdf_identity_both_recorded(self) -> None:
        data = (
            b"5 0 obj\n<< /V 1 >>\nendobj\n"
            b"prose between\n"
            b"5 0 obj\n<< /V 2 /Ref 6 0 R >>\nendobj\n"
            b"6 0 obj\n<< /V 3 >>\nendobj\n"
        )
        report = parse_bytes(data, block_size=16)
        self.assertEqual(len(report.objects), 3)
        self.assertEqual([r.seq for r in report.objects], [1, 2, 3])
        self.assertEqual([r.pdf_id for r in report.objects], ["5 0", "5 0", "6 0"])
        self.assertEqual(edge_pairs(report), [("5 0", "6 0")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
