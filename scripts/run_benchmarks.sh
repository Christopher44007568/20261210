#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
"$ROOT_DIR/scripts/build.sh"
mkdir -p "$ROOT_DIR/artifacts/validation"

run_case() {
  local workload="$1"
  local output="$2"
  "$ROOT_DIR/build/bench_stable_partition" \
    --workload "$workload" \
    --warmup 3 --rounds 9 \
    --json "$output" \
    2>&1 | tee "$ROOT_DIR/artifacts/validation/bench-${workload}.log"
}

run_case r32-heavy "$ROOT_DIR/artifacts/benchmark-report.json"
run_case r16-heavy "$ROOT_DIR/artifacts/benchmark-r16-heavy.json"
run_case u64-heavy "$ROOT_DIR/artifacts/benchmark-u64-heavy.json"
run_case u64-cheap "$ROOT_DIR/artifacts/benchmark-u64-cheap.json"

python3 - <<'PY'
import json
from pathlib import Path

root = Path.cwd()
reports = sorted((root / "artifacts").glob("benchmark*.json"))
for path in reports:
    report = json.loads(path.read_text())
    if not report["overall_passed"]:
        raise SystemExit(f"benchmark gate failed: {path}")
    print(
        f"{path.name}: workload={report['workload']} "
        f"speedup={report['comparison']['speedup_median']:.3f}x "
        f"aux_ratio={report['memory']['auxiliary_ratio_to_record_storage']:.4f}"
    )
PY

echo "Benchmark matrix passed."
