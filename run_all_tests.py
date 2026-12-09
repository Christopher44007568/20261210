#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from paged_kv_service.acceptance import run_acceptance


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1

    report = run_acceptance()
    output_path = ROOT / "artifacts" / "acceptance-report.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print("\nAcceptance gates:")
    for check in report.checks:
        status = "PASS" if check["passed"] else "FAIL"
        print(f"[{status}] {check['name']}")
    print(f"report: {output_path}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
