from __future__ import annotations

import base64
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PYTHON_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PYTHON_ROOT.parents[0]
sys.path.insert(0, str(PYTHON_ROOT))

from base64_batch import Base64BatchError, decode, encode, native_version  # noqa: E402
from base64_batch._native import candidate_library_paths, get_library  # noqa: E402


def native_library_available() -> bool:
    return any(path.exists() for path in candidate_library_paths())


@unittest.skipUnless(native_library_available(), "build the Rust cdylib with scripts/build.sh first")
class NativeCodecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        get_library()

    def test_version_and_known_vectors(self) -> None:
        self.assertEqual(native_version(), "0.1.0")
        self.assertEqual(encode(b""), b"")
        self.assertEqual(encode(b"f"), b"Zg==")
        self.assertEqual(encode(b"fo"), b"Zm8=")
        self.assertEqual(encode(b"foo"), b"Zm9v")
        self.assertEqual(decode(b"Zg=="), b"f")
        self.assertEqual(decode(b"Zm8="), b"fo")
        self.assertEqual(decode(b"Zm9v"), b"foo")

    def test_matches_python_standard_and_url_vectors(self) -> None:
        rng = random.Random(20261210)
        for length in list(range(0, 257)) + [1024, 4096, 65537]:
            payload = rng.randbytes(length)
            self.assertEqual(encode(payload, "standard", True), base64.b64encode(payload))
            self.assertEqual(encode(payload, "url", True), base64.urlsafe_b64encode(payload))
            self.assertEqual(
                decode(base64.b64encode(payload), "standard", "required", "strict"),
                payload,
            )
            self.assertEqual(
                decode(base64.urlsafe_b64encode(payload), "url", "required", "strict"),
                payload,
            )

            unpadded_standard = base64.b64encode(payload).rstrip(b"=")
            self.assertEqual(encode(payload, "standard", False), unpadded_standard)
            self.assertEqual(
                decode(unpadded_standard, "standard", "allow-missing", "strict"),
                payload,
            )
            unpadded_url = base64.urlsafe_b64encode(payload).rstrip(b"=")
            self.assertEqual(encode(payload, "url", False), unpadded_url)
            self.assertEqual(
                decode(unpadded_url, "url", "allow-missing", "strict"),
                payload,
            )

    def test_error_code_and_global_offset(self) -> None:
        with self.assertRaises(Base64BatchError) as context:
            decode(b"Z g")
        self.assertEqual(context.exception.code, 1)
        self.assertEqual(context.exception.offset, 1)

        with self.assertRaises(Base64BatchError) as context:
            decode(b"Zg", padding="required")
        self.assertEqual(context.exception.code, 3)
        self.assertEqual(context.exception.offset, 2)

        with self.assertRaises(Base64BatchError) as context:
            decode(b"Zh==", tail="strict")
        self.assertEqual(context.exception.code, 6)
        self.assertEqual(context.exception.offset, 1)

    def test_url_rejects_standard_symbols(self) -> None:
        with self.assertRaises(Base64BatchError) as context:
            decode(b"++++", variant="url")
        self.assertEqual(context.exception.offset, 0)


@unittest.skipUnless(native_library_available(), "build the Rust cdylib with scripts/build.sh first")
class PythonEntryCliTests(unittest.TestCase):
    def run_cli(self, *arguments: str, input_bytes: bytes | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PYTHON_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "batch_base64.py"), *arguments],
            input=input_bytes,
            capture_output=True,
            check=False,
            env=env,
        )

    def test_stdin_stdout_roundtrip(self) -> None:
        payload = bytes(range(256)) * 16
        encoded = self.run_cli("encode", "--variant", "url", "--no-padding", input_bytes=payload)
        self.assertEqual(encoded.returncode, 0, encoded.stderr)
        expected = base64.urlsafe_b64encode(payload).rstrip(b"=")
        self.assertEqual(encoded.stdout, expected)

        decoded = self.run_cli(
            "decode", "--variant", "url", "--padding", "allow-missing", input_bytes=encoded.stdout
        )
        self.assertEqual(decoded.returncode, 0, decoded.stderr)
        self.assertEqual(decoded.stdout, payload)

    def test_directory_batch_naming_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_dir = root / "inputs"
            encoded_dir = root / "encoded"
            decoded_dir = root / "decoded"
            input_dir.mkdir()
            files = {
                "alpha.bin": b"hello alpha",
                "beta-data.dat": bytes(range(128)),
            }
            for name, payload in files.items():
                (input_dir / name).write_bytes(payload)

            result = self.run_cli(
                "encode",
                "--variant",
                "standard",
                "--input-dir",
                str(input_dir),
                "--output-dir",
                str(encoded_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for name, payload in files.items():
                encoded_path = encoded_dir / f"{name}.b64"
                self.assertTrue(encoded_path.exists(), result.stderr)
                self.assertEqual(encoded_path.read_bytes(), base64.b64encode(payload))

            result = self.run_cli(
                "decode",
                "--input-dir",
                str(encoded_dir),
                "--output-dir",
                str(decoded_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for name, payload in files.items():
                self.assertEqual((decoded_dir / name).read_bytes(), payload)

    def test_bad_file_batch_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_dir = root / "in"
            output_dir = root / "out"
            input_dir.mkdir()
            (input_dir / "good.txt").write_bytes(b"good")
            (input_dir / "bad.txt").write_bytes(b"not base64!!!")
            result = self.run_cli("decode", "--input-dir", str(input_dir), "--output-dir", str(output_dir))
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"bad.txt", result.stderr)
            self.assertTrue((output_dir / "good.txt.decoded").exists())

    def test_module_entry_help(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PYTHON_ROOT)
        result = subprocess.run(
            [sys.executable, "-m", "base64_batch", "encode", "--help"],
            capture_output=True,
            check=False,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertIn(b"--variant", result.stdout)


if __name__ == "__main__":
    unittest.main()
