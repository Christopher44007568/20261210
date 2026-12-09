#!/usr/bin/env python3
import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "wasmflow-validate"
RICH = ROOT / "tests" / "fixtures" / "rich.wasm"
MINIMAL = bytes.fromhex(
    "0061736d010000000104016000000302010007050101660000"
    "0a0701050041011a0b"
)


def run_cli(*args, input_bytes=None):
    return subprocess.run(
        [str(CLI), "validate", *args],
        cwd=ROOT,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


@unittest.skipUnless(CLI.exists(), "build/wasmflow-validate is not built")
class CliContractTests(unittest.TestCase):
    def test_minimal_json_manifest(self):
        path = ROOT / "build" / "minimal-test.wasm"
        path.write_bytes(MINIMAL)
        try:
            result = run_cli("--json", str(path))
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            report = json.loads(result.stdout)
            self.assertTrue(report["ok"])
            self.assertEqual(report["exports"], [
                {"name": "f", "kind": 0, "index": 0}
            ])
            self.assertEqual(report["offset"], 0)
        finally:
            path.unlink(missing_ok=True)

    def test_chunk_modes_have_identical_semantic_report(self):
        if not RICH.exists():
            self.skipTest("rich fixture missing")
        reports = {}
        for chunk in (1, 2, 7, 65536):
            result = run_cli("--json", f"--chunk-size={chunk}", str(RICH))
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            reports[chunk] = json.loads(result.stdout)
        keys = [
            "ok", "error_code", "message", "offset", "token_offset",
            "imports", "exports", "custom_sections", "type_count",
            "function_count", "code_count", "instruction_count",
        ]
        base = {key: reports[65536][key] for key in keys}
        for chunk, report in reports.items():
            actual = {key: report[key] for key in keys}
            self.assertEqual(actual, base, f"chunk {chunk} differs")

    def test_stdin_byte_chunk(self):
        result = run_cli("--json", "--chunk-size=1", "-", input_bytes=MINIMAL)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["export_count"], 1)

    def test_invalid_module_exit_code_and_offset(self):
        bad = bytearray(MINIMAL)
        bad[30] = 0xFF
        path = ROOT / "build" / "bad-cli.wasm"
        path.write_bytes(bad)
        try:
            result = run_cli("--json", "--chunk-size=1", str(path))
            self.assertEqual(result.returncode, 3)
            report = json.loads(result.stdout)
            self.assertFalse(report["ok"])
            self.assertEqual(report["error_code"], "INVALID_OPCODE")
            self.assertEqual(report["offset"], 31)
        finally:
            path.unlink(missing_ok=True)

    def test_missing_file_exit_code(self):
        result = run_cli("--json", str(ROOT / "does-not-exist.wasm"))
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
