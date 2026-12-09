#!/usr/bin/env bash
# 一键验证：单元测试 -> 吞吐/资源基准 -> 端到端验收，日志写入 artifacts/。
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p artifacts

echo "== [1/3] unit tests =="
python3 -m unittest discover -s tests -p 'test_*.py' -v 2>&1 | tee artifacts/unittest.log

echo "== [2/3] benchmark (5,000,000 records/s gate) =="
python3 -m stratified_risk.benchmark \
  --records 5000000 --batch-size 1000000 \
  --require-throughput 5000000 \
  --output artifacts/benchmark-report.json 2>&1 | tee artifacts/benchmark-run.log

echo "== [3/3] acceptance scenario =="
python3 acceptance.py 2>&1 | tee artifacts/acceptance-run.log

echo "全部完成：artifacts/acceptance-report.json 与 artifacts/benchmark-report.json"
