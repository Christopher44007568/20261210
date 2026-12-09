#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
mkdir -p artifacts build

echo "==> Build (C++17, zero third-party dependencies)"
make -j"$(nproc)" all

echo "==> Correctness and chunk-equivalence tests"
./build/test_turtle 2>&1 | tee artifacts/test.log

echo "==> ASan + UBSan"
make asan 2>&1 | tee artifacts/asan.log

echo "==> Throughput gate (256 MiB, 64 KiB chunks, minimal count sink)"
./build/bench_turtle \
  --bytes 268435456 \
  --chunk 65536 \
  --runs 5 \
  --sink count \
  --report artifacts/benchmark-report.json \
  2>&1 | tee artifacts/bench.log

python3 - <<'PY'
import json
import re
from pathlib import Path
from datetime import datetime, timezone

root = Path(".")
benchmark = json.loads((root / "artifacts/benchmark-report.json").read_text())
test_log = (root / "artifacts/test.log").read_text()
match = re.search(r"Turtle stream tests:\s*(\d+) checks,\s*(\d+) failures", test_log)
test_checks = int(match.group(1)) if match else 0
test_failures = int(match.group(2)) if match else 1
asan_log = (root / "artifacts/asan.log").read_text()
asan_passed = "0 failures" in asan_log and "ERROR: AddressSanitizer" not in asan_log

if test_failures != 0 or not asan_passed or not benchmark.get("passed"):
    raise SystemExit(
        f"acceptance failed: tests={test_checks}/{test_failures}, "
        f"asan={asan_passed}, benchmark_passed={benchmark.get('passed')}"
    )

acceptance = {
    "tool": "turtle-stream",
    "status": "passed",
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "test_checks": test_checks,
    "test_failures": test_failures,
    "asan_ubsan": "passed",
    "throughput_gate_mb_per_second_decimal": 80.0,
    "benchmark": {
        "bytes": benchmark["bytes"],
        "chunk_bytes": benchmark["chunk_bytes"],
        "runs": benchmark["runs"],
        "median_mib_per_second": benchmark["median_mib_per_second"],
        "median_mb_per_second_decimal": benchmark["median_mb_per_second_decimal"],
        "best_mb_per_second_decimal": benchmark["best_mb_per_second_decimal"],
        "triples": benchmark["triples"],
        "peak_statement_bytes": benchmark["peak_statement_bytes"],
        "max_rss_kb": benchmark["max_rss_kb"],
        "passed": benchmark["passed"],
    },
}
(root / "artifacts/acceptance-report.json").write_text(
    json.dumps(acceptance, indent=2) + "\n"
)
print(
    "ACCEPTANCE OK:",
    f"{test_checks} checks, {test_failures} failures;",
    f"{benchmark['median_mb_per_second_decimal']:.1f} MB/s median;",
    f"peak_statement_bytes={benchmark['peak_statement_bytes']};",
    f"max_rss_kb={benchmark['max_rss_kb']}",
)
PY

echo "All acceptance checks passed. Reports: artifacts/test.log, artifacts/asan.log, artifacts/benchmark-report.json"
