#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

make build
python3 -m unittest discover -s tests -v
python3 acceptance.py

python3 - <<'PY'
import json
from pathlib import Path
path = Path("artifacts/run-all-report.json")
acceptance = json.loads(Path("artifacts/acceptance_report.json").read_text())
unit_log = "artifacts/unittest-last.log"
report = {
    "overall_pass": acceptance["passed"],
    "acceptance_checks": f"{sum(c['passed'] for c in acceptance['checks'])}/{len(acceptance['checks'])}",
    "acceptance_report": str(Path("artifacts/acceptance_report.json")),
    "benchmark_report": str(Path("artifacts/benchmark_report.json")),
    "memory_report": str(Path("artifacts/memory_report.json")),
}
path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(report, indent=2, ensure_ascii=False))
PY
