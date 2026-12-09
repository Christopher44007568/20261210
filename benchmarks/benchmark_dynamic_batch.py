#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paged_kv_service.acceptance import (
    run_batch_equivalence_check,
    run_capacity_check,
    run_fragmentation_check,
    run_latency_check,
    run_lifecycle_safety_check,
    run_prefix_sharing_check,
)


def main() -> int:
    checks = [
        run_batch_equivalence_check(),
        run_prefix_sharing_check(),
        run_lifecycle_safety_check(),
        run_capacity_check(),
        run_fragmentation_check(),
        run_latency_check(quick=False),
    ]
    report: Dict[str, Any] = {check.name: check.to_dict() for check in checks}
    output = json.dumps(report, ensure_ascii=False, indent=2)
    print(output)

    output_path = ROOT / "artifacts" / "benchmark-report.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(output + "\n", encoding="utf-8")
    return 0 if all(check.passed for check in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
