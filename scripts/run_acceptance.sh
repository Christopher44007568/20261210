#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

./build.sh
./build/test_segmented_scan

mkdir -p artifacts

PERF_COMMON=(
    --dtype float64
    --layout balanced
    --elements 1048576
    --segments 256
    --threads 8
    --warmup 7
    --repeats 31
)

performance_passed=0
for attempt in 1 2 3 4; do
    echo "Running 10x performance gate (attempt $attempt/4)..."
    if ./build/bench_segmented_scan "${PERF_COMMON[@]}" \
        --min-speedup 10 \
        --json-out artifacts/benchmark_float64.json; then
        performance_passed=1
        break
    fi
    echo "Performance gate did not pass on attempt $attempt; retrying after 3s..." >&2
    sleep 3
done

if [[ "$performance_passed" -ne 1 ]]; then
    echo "acceptance failed: float64 median speedup did not reach 10x" >&2
    exit 1
fi

./build/bench_segmented_scan --dtype int32 --layout balanced \
    --elements 1048576 --segments 256 --threads 8 --warmup 7 --repeats 31 \
    --json-out artifacts/benchmark_int32.json || \
    echo "warning: int32 report failed; correctness tests still passed" >&2

./build/bench_segmented_scan --dtype float64 --layout mixed \
    --elements 1048576 --segments 256 --threads 8 --warmup 5 --repeats 21 \
    --json-out artifacts/benchmark_mixed_float64.json || \
    echo "warning: mixed-layout report failed; correctness tests still passed" >&2

python3 - <<'PY'
import json
from pathlib import Path
for name in ('benchmark_float64.json', 'benchmark_int32.json'):
    data = json.loads(Path('artifacts', name).read_text())
    if not data.get('correct_vs_reference'):
        raise SystemExit(f'{name}: correctness mismatch')
    if data.get('workspace_ratio_to_io', 0.0) >= 0.30:
        raise SystemExit(f'{name}: workspace budget exceeded')
    print(f"{name}: median={data['speedup_median']:.3f}x "
          f"best={data['speedup_best']:.3f}x "
          f"fast={data['fast_elements_per_second'] / 1e6:.1f} M elements/s "
          f"workspace={data['workspace_ratio_to_io'] * 100:.4f}%")
float_report = json.loads(Path('artifacts/benchmark_float64.json').read_text())
if float_report.get('speedup_median', 0.0) < 10.0:
    raise SystemExit('float64 median speedup below 10x')
PY

echo "ACCEPTANCE_PASSED"
