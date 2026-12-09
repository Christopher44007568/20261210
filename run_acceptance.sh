#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

mkdir -p artifacts

echo "== Rust formatting =="
cargo fmt --all -- --check

echo "== Rust Clippy =="
cargo clippy --all-targets --release -- -D warnings

echo "== Rust release tests =="
cargo test --release --all-targets -- --test-threads="${TEST_THREADS:-4}"

echo "== Python tests =="
PYTHONPATH=python python3 -m unittest discover -s python/tests -v

echo "== Build release artifacts =="
./scripts/build.sh

echo "== Rust acceptance gates =="
./target/release/base64-acceptance --json artifacts/acceptance-report.json

echo "== Throughput benchmarks =="
./scripts/bench.sh

echo
echo "All acceptance steps completed."
echo "Reports:"
echo "  artifacts/acceptance-report.json"
echo "  artifacts/benchmark-report.json"
echo "  artifacts/benchmark-url-report.json"
