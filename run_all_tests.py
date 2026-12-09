#!/usr/bin/env python3
"""Run all regression tests and the performance/resource acceptance gate."""

from __future__ import annotations

import glob
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for candidate in glob.glob("/home/hj/.local/lib/python*/site-packages") + [
    str(Path.home() / ".local" / "lib" / "python3.12" / "site-packages")
]:
    if Path(candidate).is_dir() and candidate not in sys.path:
        sys.path.insert(0, candidate)


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(
        str(ROOT / "tests"), pattern="test_*.py", top_level_dir=str(ROOT)
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1

    if "--no-benchmark" not in sys.argv:
        from packed_sequences.benchmark import run_benchmark

        report = run_benchmark(
            warmup_iterations=10,
            measured_iterations=30,
            threads=8,
        )
        print("\n" + report.render())
        if not report.passed:
            return 1

    print("\nALL CORRECTNESS, RESOURCE, AND THROUGHPUT GATES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
