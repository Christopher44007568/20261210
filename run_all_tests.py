#!/usr/bin/env python3
"""One-command validation: unittest suite plus the 80 MB/s resource benchmark.

Usage:  python3 run_all_tests.py [--skip-bench] [--size-mb 64]
"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run_unit_tests() -> bool:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


def run_benchmark(size_mb: float) -> bool:
    from pdf_fragments.benchmark import run_benchmark

    result = run_benchmark(
        size_mb=size_mb,
        object_count=2000,
        big_stream_mb=max(4.0, size_mb / 16),
        as_json=False,
    )
    return bool(result["thresholds_passed"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-bench", action="store_true")
    parser.add_argument("--size-mb", type=float, default=64.0)
    args = parser.parse_args(argv)

    tests_ok = run_unit_tests()
    bench_ok = True
    if not args.skip_bench:
        print("\n=== benchmark ===")
        bench_ok = run_benchmark(args.size_mb)

    print("\n=== summary ===")
    print(f"unit tests: {'PASS' if tests_ok else 'FAIL'}")
    if not args.skip_bench:
        print(f"benchmark : {'PASS' if bench_ok else 'FAIL'}")
    return 0 if tests_ok and bench_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
