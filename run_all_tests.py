#!/usr/bin/env python3
"""One-click verification: unit tests followed by the acceptance gates.

Usage::

    python3 run_all_tests.py

Runs the stdlib ``unittest`` suite under ``tests/`` and then
``acceptance.py`` (which writes ``artifacts/acceptance_report.json``).
Exits non-zero if any layer fails.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def run_unit_tests() -> bool:
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


def run_acceptance() -> bool:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "acceptance.py")],
        cwd=str(ROOT),
        check=False,
    )
    return proc.returncode == 0


def main() -> int:
    print("=" * 78)
    print("STEP 1/2: unit tests")
    print("=" * 78)
    if not run_unit_tests():
        print("UNIT TESTS FAILED")
        return 1
    print("=" * 78)
    print("STEP 2/2: acceptance gates")
    print("=" * 78)
    if not run_acceptance():
        print("ACCEPTANCE GATES FAILED")
        return 1
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
