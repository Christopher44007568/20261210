#!/usr/bin/env bash
# Fast local verification: formatting, Rust unit tests, Python oracle tests.
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=scripts/toolchain_env.sh
source ./scripts/toolchain_env.sh

echo "== toolchain =="
rustc --version
cargo --version
python3 --version

echo "== cargo fmt --check =="
cargo fmt --check

echo "== cargo test (release) =="
cargo test --release

echo "== Python high-precision oracle unit tests =="
python3 python/tests/test_reference.py

echo "run_tests.sh: ALL TESTS PASSED"
