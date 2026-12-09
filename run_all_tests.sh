#!/usr/bin/env bash
# One-command full acceptance for rate-interval:
#   formatting -> clippy -D warnings -> Rust tests -> Python oracle tests
#   -> end-to-end differential acceptance + throughput gate + reports.
#
# Exit code is non-zero if any gate fails. Reports are written to artifacts/.
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=scripts/toolchain_env.sh
source ./scripts/toolchain_env.sh

echo "== toolchain =="
rustc --version
cargo --version
python3 --version

echo "== 1/5 cargo fmt --check =="
cargo fmt --check

echo "== 2/5 cargo clippy ( -D warnings ) =="
cargo clippy --all-targets --release -- -D warnings

echo "== 3/5 cargo test --release =="
cargo test --release

echo "== 4/5 Python Decimal oracle unit tests =="
python3 python/tests/test_reference.py

echo "== 5/5 end-to-end acceptance + 5M/s throughput gate =="
python3 acceptance.py

echo
echo "run_all_tests.sh: ALL GATES PASSED"
echo "  artifacts/acceptance_report.json"
echo "  artifacts/benchmark_report.json"
