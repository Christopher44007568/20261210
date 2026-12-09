#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ensure_cargo() {
    local candidates=(
        "$HOME/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin/cargo"
        "$HOME/.cargo/bin/cargo"
        "$HOME/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin/cargo"
        "/home/hj/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin/cargo"
        "/home/hj/.codex-relay-home-0nzuufut/.cargo/bin/cargo"
        "$(command -v cargo 2>/dev/null || true)"
    )

    local candidate
    for candidate in "${candidates[@]}"; do
        if [[ -x "$candidate" ]]; then
            export PATH="$(dirname "$candidate"):$PATH"
            return 0
        fi
    done

    echo "error: cargo was not found in PATH or common Rust install locations" >&2
    exit 127
}

ensure_cargo

echo "==> rustfmt check"
cargo fmt --all -- --check

echo "==> cargo test --all-targets"
cargo test --all-targets

echo "==> cargo test --doc"
cargo test --doc

if cargo clippy --version >/dev/null 2>&1; then
    echo "==> clippy"
    cargo clippy --all-targets -- -D warnings
else
    echo "==> clippy is not installed; skipping"
fi

mkdir -p artifacts

echo "==> release benchmark: core delta workloads (2 GB/s gate)"
cargo build --release --bin delta-block-bench
./target/release/delta-block-bench \
    --json artifacts/benchmark-result.json

echo "==> release stress benchmark: all edge distributions (report only)"
./target/release/delta-block-bench \
    --pattern all \
    --iterations 5 \
    --warmup 1 \
    --required-gbps 0 \
    --json artifacts/stress-benchmark.json

echo "All checks passed."
