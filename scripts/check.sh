#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -f "$HOME/.cargo/env" ]]; then
  # shellcheck disable=SC1090
  source "$HOME/.cargo/env"
fi

if ! command -v cargo >/dev/null 2>&1; then
  for cargo_env in "$HOME/.cargo/env" /home/hj/.cargo/env; do
    if [[ -f "$cargo_env" ]]; then
      # shellcheck disable=SC1090
      source "$cargo_env"
      break
    fi
  done
fi

if ! command -v cargo >/dev/null 2>&1; then
  echo "error: cargo/Rust toolchain was not found" >&2
  exit 127
fi
echo "==> cargo fmt check"
cargo fmt --all -- --check

echo "==> cargo test --all-targets"
cargo test --all-targets

echo "==> cargo build --release"
cargo build --release

echo "==> bitbatch acceptance (formal 12x and memory gates)"
./target/release/bitbatch-acceptance

echo
echo "All local checks passed."
echo "Run the formal benchmark with:"
echo "  cargo run --release --bin bitbatch-bench -- --json artifacts/benchmark-result.json"
