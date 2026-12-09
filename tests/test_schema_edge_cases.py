from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from paircorr import CorrelationAccumulator, compute_correlation_matrix, run_shards
from paircorr.io import read_table


class TestSchemaInference(unittest.TestCase):
    def test_dict_rows_without_declared_variables(self):
        rows = [
            {"a": 1.0, "b": 2.0},
            {"a": 2.0, "b": 4.0},
            {"a": 3.0, "b": 6.0},
            {"a": 4.0, "b": None},
        ]
        report = compute_correlation_matrix(rows)
        self.assertEqual(list(report.variables), ["a", "b"])
        self.assertEqual(report.counts[0][1], 3)
        self.assertAlmostEqual(report.correlations[0][1], 1.0, delta=1e-12)
        self.assertEqual(report.total_rows, 4)
        self.assertEqual(report.missing_cells, 1)

    def test_single_dict_update_infers_names(self):
        acc = CorrelationAccumulator()
        acc.update({"x": 1.0, "y": 2.0})
        self.assertEqual(acc.variables, ["x", "y"])
        acc.update({"x": 2.0, "y": 4.0})
        self.assertEqual(acc.report().pair("x", "y").n, 2)

    def test_diagonal_undefined_pair_result_is_none(self):
        report = CorrelationAccumulator(["z"]).update_batch([[1.0], [1.0]]).report()
        pair = report.pair("z", "z")
        self.assertIsNone(pair.correlation)
        self.assertEqual(pair.status, "zero_variance_x")


class TestWorkerMetadata(unittest.TestCase):
    def test_worker_report_carries_row_and_missing_counts(self):
        rows = [
            [1.0, 2.0], [2.0, 4.0], [3.0, None], [None, 8.0],
            [5.0, 10.0], [6.0, 12.0], [7.0, 14.0], [8.0, 16.0],
        ]
        report = run_shards(rows, ["a", "b"], workers=2, shard_count=4)
        self.assertEqual(report.total_rows, 8)
        self.assertEqual(report.missing_cells, 2)
        self.assertEqual(report.counts[0][1], 6)


class TestTsvDispatch(unittest.TestCase):
    def test_explicit_tsv_format(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "data.txt"
            path.write_text("a\tb\n1\t2\n3\t4\n", encoding="utf-8")
            names, rows = read_table(path, fmt="tsv")
            self.assertEqual(names, ["a", "b"])
            self.assertEqual(rows, [[1.0, 2.0], [3.0, 4.0]])

    def test_cli_explicit_tsv(self):
        import subprocess
        import sys
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.txt"
            path.write_text("a\tb\n1\t2\n2\t4\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "paircorr.cli", "matrix", str(path),
                 "--format", "tsv", "--pretty"],
                cwd=str(root), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["variables"], ["a", "b"])
            self.assertEqual(payload["counts"][0][1], 2)


if __name__ == "__main__":
    unittest.main()
