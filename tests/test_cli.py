from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "jpegscan"
FIXTURES = ROOT / "tests" / "fixtures"


@unittest.skipUnless(CLI.is_file(), "run `make` before CLI tests")
class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(CLI), *args],
            cwd=ROOT,
            check=False,
            text=True,
            capture_output=True,
            timeout=30,
        )

    def scan_json(self, path: Path, chunk_size: int | None = None) -> dict:
        args = ["scan", "--json"]
        if chunk_size is not None:
            args.extend(["--chunk-size", str(chunk_size)])
        args.append(str(path))
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_real_fixture_json_is_chunk_invariant(self) -> None:
        fixtures = sorted(FIXTURES.glob("*.jpg"))
        self.assertGreaterEqual(len(fixtures), 3)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                baseline = self.scan_json(fixture)
                self.assertTrue(baseline["ok"])
                self.assertGreaterEqual(baseline["frame_count"] if "frame_count" in baseline else len(baseline["frames"]), 1)
                for chunk_size in (1, 2, 3, 7, 64, 4096):
                    chunked = self.scan_json(fixture, chunk_size)
                    self.assertEqual(chunked, baseline)

    def test_human_report_contains_dimensions_and_data_range(self) -> None:
        fixture = FIXTURES / "real-baseline-color.jpg"
        result = self.run_cli("scan", str(fixture))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("64x48", result.stdout)
        self.assertIn("data[589,1355)", result.stdout)

    def test_truncated_fixture_rejection_is_chunk_invariant(self) -> None:
        source = (FIXTURES / "real-baseline-color.jpg").read_bytes()
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as temp:
            temp.write(source[: len(source) // 2])
            truncated = Path(temp.name)
        try:
            outputs = []
            for chunk_size in (None, 1, 7, 64):
                args = ["scan", "--json"]
                if chunk_size is not None:
                    args.extend(["--chunk-size", str(chunk_size)])
                args.append(str(truncated))
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 3)
                report = json.loads(result.stdout)
                self.assertFalse(report["ok"])
                self.assertIn(report["reason"], {
                    "truncated_segment_payload",
                    "truncated_entropy_data",
                    "truncated_marker_prefix_in_scan",
                    "truncated_segment_length",
                    "truncated_marker_or_missing_eoi",
                })
                outputs.append((report["reason"], report["error_offset"],
                                report["error_end_offset"]))
            self.assertEqual(len(set(outputs)), 1, outputs)
        finally:
            truncated.unlink(missing_ok=True)

    def test_invalid_chunk_size_is_usage_error(self) -> None:
        result = self.run_cli("scan", "--chunk-size", "0", "anything.jpg")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid --chunk-size", result.stderr)

    def test_missing_file_is_io_error(self) -> None:
        result = self.run_cli("scan", "--json", str(ROOT / "does-not-exist.jpg"))
        self.assertEqual(result.returncode, 4)


if __name__ == "__main__":
    unittest.main()
