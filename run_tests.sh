#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# shellcheck source=scripts/toolchain_env.sh
source "$ROOT/scripts/toolchain_env.sh"

echo "== toolchain =="
cargo --version
rustc --version
python3 --version

echo "== format =="
cargo fmt --all -- --check

echo "== clippy =="
cargo clippy --all-targets --release -- -D warnings

echo "== release tests =="
cargo test --release --all-targets

echo "== build release CLI =="
cargo build --release --bin dotstream

echo "== release benchmark report =="
mkdir -p artifacts
./target/release/dotstream bench \
  --bytes 100000000 \
  --chunk-size 65536 \
  --runs 7 \
  --gate 100 \
  --report artifacts/benchmark-report.json \
  --check

echo "== Python CLI/chunk acceptance =="
python3 scripts/acceptance.py

echo "run_tests.sh: ALL CHECKS PASSED"
