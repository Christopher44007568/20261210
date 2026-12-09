"""End-to-end tests for the C CLI and the ``python -m multiscan`` entry."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401

from multiscan import reference_scan


def ensure_cli_built():
    if os.path.exists(_paths.CLI_BIN):
        return
    subprocess.run(["make", "-C", _paths.ROOT, "all"], check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def run_cli(args, input_bytes=None):
    return subprocess.run(
        [_paths.CLI_BIN, "scan", *args],
        input=input_bytes, capture_output=True, check=False,
    )


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_cli_built()

    def _write(self, name, data: bytes) -> str:
        path = os.path.join(self._tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="ms-cli-")

    def test_tsv_matches_reference_and_order(self):
        patterns = b"abc\nabcd\nabcde\n"
        data = b"xxabcdxxabcdeyabc\n"
        pfile = self._write("pats.txt", patterns)
        ifile = self._write("in.bin", data)
        proc = run_cli(["--patterns", pfile, "--input", ifile])
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        rows = [tuple(map(int, line.split(b"\t")))
                for line in proc.stdout.splitlines() if line.strip()]
        ref = reference_scan(patterns.split(b"\n")[:-1], data)
        self.assertEqual(rows, ref)

    def test_json_format(self):
        pfile = self._write("pats.txt", b"ab\n")
        ifile = self._write("in.bin", b"abab")
        proc = run_cli(["--patterns", pfile, "--input", ifile,
                        "--format", "json"])
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        payload = json.loads(proc.stdout.decode())
        self.assertEqual(payload["hits"], [[0, 0, 2], [0, 2, 4]])

    def test_ignore_case_flag(self):
        pfile = self._write("pats.txt", b"ABC\n")
        ifile = self._write("in.bin", b"abc ABC")
        proc = run_cli(["--patterns", pfile, "--input", ifile, "--ignore-case"])
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        rows = [tuple(map(int, line.split(b"\t"))) for line in proc.stdout.splitlines()]
        self.assertEqual(rows, [(0, 0, 3), (0, 4, 7)])

    def test_binary_input_and_tail_marker(self):
        marker = b"\x00\x01TAIL\xfe\xff"
        data = bytes(range(256)) * 8 + marker
        pfile = self._write("pats.txt", marker + b"\n")
        ifile = self._write("in.bin", data)
        proc = run_cli(["--patterns", pfile, "--input", ifile])
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        rows = [tuple(map(int, line.split(b"\t"))) for line in proc.stdout.splitlines()]
        self.assertIn((0, len(data) - len(marker), len(data)), rows)

    def test_stats_to_stderr(self):
        pfile = self._write("pats.txt", b"abc\n")
        ifile = self._write("in.bin", b"abc" * 1000)
        proc = run_cli(["--patterns", pfile, "--input", ifile, "--stats"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn(b"gb_per_s=", proc.stderr)
        self.assertIn(b"index_ratio=", proc.stderr)

    def test_missing_pattern_file_fails(self):
        proc = run_cli(["--patterns", os.path.join(self._tmp, "nope"),
                        "--input", self._write("in", b"x")])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b"cannot open", proc.stderr)

    def test_version(self):
        proc = subprocess.run([_paths.CLI_BIN, "--version"],
                              capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0)
        self.assertIn(b"multiscan", proc.stdout)

    def test_python_module_entry(self):
        pfile = self._write("pats.txt", b"abc\n")
        ifile = self._write("in.bin", b"abcabc")
        env = dict(os.environ, PYTHONPATH=_paths.PYTHON_DIR)
        proc = subprocess.run(
            [sys.executable, "-m", "multiscan", "scan",
             "--patterns", pfile, "--input", ifile],
            capture_output=True, check=False, env=env, cwd=_paths.ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        rows = [tuple(map(int, line.split())) for line in proc.stdout.splitlines()]
        self.assertEqual(rows, [(0, 0, 3), (0, 3, 6)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
