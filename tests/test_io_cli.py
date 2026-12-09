from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from paircorr.io import read_csv, read_json, read_jsonl, read_table

ROOT = Path(__file__).resolve().parent.parent


class TestReaders(unittest.TestCase):
    def test_csv_header_and_missing_tokens(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.csv"
            path.write_text("a,b,c\n1,2,3\n,NA,5\n4,,6\n", encoding="utf-8")
            names, rows = read_csv(path)
            self.assertEqual(names, ["a", "b", "c"])
            self.assertEqual(rows[0], [1.0, 2.0, 3.0])
            self.assertEqual(rows[1], [None, None, 5.0])
            self.assertEqual(rows[2], [4.0, None, 6.0])

    def test_csv_no_header(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.csv"
            path.write_text("1,2\n3,4\n", encoding="utf-8")
            names, rows = read_csv(path, has_header=False)
            self.assertEqual(names, ["v0", "v1"])
            self.assertEqual(rows, [[1.0, 2.0], [3.0, 4.0]])

    def test_csv_sentinel(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.csv"
            path.write_text("a,b\n1,2\n2,-999\n", encoding="utf-8")
            names, rows = read_csv(path, missing_values=[-999])
            self.assertEqual(rows[1][1], None)
            self.assertEqual(names, ["a", "b"])

    def test_json_list_of_lists_and_object(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "a.json"
            p1.write_text(json.dumps([[1, 2], [3, None]]), encoding="utf-8")
            names, rows = read_json(p1)
            self.assertEqual(names, ["v0", "v1"])
            self.assertEqual(rows[1], [3.0, None])

            p2 = Path(td) / "b.json"
            p2.write_text(json.dumps({
                "variables": ["x", "y"],
                "rows": [{"x": 1, "y": 2}, {"x": None, "y": 4}],
            }), encoding="utf-8")
            names2, rows2 = read_json(p2)
            self.assertEqual(names2, ["x", "y"])
            self.assertEqual(rows2[1], [None, 4.0])

    def test_jsonl(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.jsonl"
            path.write_text('{"a": 1, "b": 2}\n{"a": 3, "b": null}\n', encoding="utf-8")
            names, rows = read_jsonl(path)
            self.assertEqual(names, ["a", "b"])
            self.assertEqual(rows, [[1.0, 2.0], [3.0, None]])

    def test_read_table_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.tsv"
            path.write_text("a\tb\n1\t2\n", encoding="utf-8")
            names, rows = read_table(path)
            self.assertEqual(names, ["a", "b"])
            self.assertEqual(rows[0], [1.0, 2.0])


class TestCli(unittest.TestCase):
    def test_cli_matrix_json_and_workers(self):
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "d.csv"
            csv_path.write_text(
                "a,b\n1,2\n2,4\n3,6\n4,NA\n5,10\n", encoding="utf-8"
            )
            out = Path(td) / "r.json"
            proc = subprocess.run(
                [sys.executable, "-m", "paircorr.cli", "matrix", str(csv_path),
                 "--out", str(out), "--workers", "2"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["variables"], ["a", "b"])
            self.assertEqual(payload["counts"][0][1], 4)
            self.assertEqual(payload["statuses"][0][1], "ok")
            self.assertAlmostEqual(payload["correlations"][0][1], 1.0, delta=1e-12)

    def test_cli_version(self):
        proc = subprocess.run(
            [sys.executable, "-m", "paircorr.cli", "--version"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("paircorr", proc.stdout)


if __name__ == "__main__":
    unittest.main()
