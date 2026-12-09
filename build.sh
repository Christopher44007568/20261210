#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if command -v cargo >/dev/null 2>&1; then
  CARGO=(cargo)
elif [[ -x "$HOME/.local/bin/cargo" ]]; then
  CARGO=("$HOME/.local/bin/cargo")
else
  echo "error: cargo/Rust toolchain not found. Install Rust 1.75+ or ensure ~/.local/bin is on PATH." >&2
  exit 127
fi

CARGO_NET_OFFLINE=true "${CARGO[@]}" build --release --lib --bins
echo "Built native library: target/release/librectsum2d.so"
