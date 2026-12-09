#!/usr/bin/env python3
"""Independent Python-table oracle for the installed CLI."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

POLY = 0x82F63B78
TABLE = []
for index in range(256):
    crc = index
    for _ in range(8):
        crc = (POLY ^ (crc >> 1)) if crc & 1 else crc >> 1
    TABLE.append(crc & 0xFFFFFFFF)


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc = (crc >> 8) ^ TABLE[(crc ^ byte) & 0xFF]
    return crc ^ 0xFFFFFFFF


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    cli = root / "build" / "crc32c"
    if not cli.is_file():
        raise SystemExit(f"missing {cli}; run make cli first")

    lengths = [0, 1, 2, 7, 8, 31, 32, 63, 64, 255, 256, 4096, 100_000]
    with tempfile.TemporaryDirectory(prefix="crc32c-reference-") as directory:
        for length in lengths:
            data = bytes((index * 131 + (index >> 5) * 17) & 0xFF
                         for index in range(length))
            path = Path(directory) / f"input-{length}.bin"
            path.write_bytes(data)
            result = subprocess.run(
                [str(cli), "hash", str(path), "--chunk-size", "37"],
                check=True,
                capture_output=True,
                text=True,
            )
            actual = int(result.stdout.split()[0], 16)
            expected = crc32c(data)
            if actual != expected:
                raise SystemExit(
                    f"length {length}: CLI {actual:08x} != Python {expected:08x}"
                )

        empty = Path(directory) / "empty.bin"
        empty.write_bytes(b"")
        result = subprocess.run([str(cli), "hash", str(empty)],
                                check=True, capture_output=True, text=True)
        if result.stdout.split()[0] != "00000000":
            raise SystemExit(f"empty CLI result was {result.stdout!r}")

    print(f"Python reference oracle passed for {len(lengths)} lengths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
