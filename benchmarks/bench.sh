#!/usr/bin/env bash
# Throughput micro-benchmarks (go test -bench) and the JSON acceptance run.
set -euo pipefail
cd "$(dirname "$0")/.."
GO_BIN="${GO:-$(command -v go || echo /home/hj/go/bin/go)}"
"$GO_BIN" test -run='^$' -bench=. -benchtime=3s -count=1 .
"$GO_BIN" run ./cmd/mysqlbench -report-dir artifacts
