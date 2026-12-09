#!/usr/bin/env bash
# Ensure cargo/rustc are usable even when this repository is run from an
# isolated Codex HOME whose rustup shim has no default toolchain.

if cargo --version >/dev/null 2>&1 && rustc --version >/dev/null 2>&1; then
  return 0 2>/dev/null || exit 0
fi

candidates=(
  "/home/hj/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin"
  "$HOME/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin"
  "$HOME/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin"
)

for candidate in "${candidates[@]}"; do
  if [ -x "$candidate/cargo" ] && [ -x "$candidate/rustc" ]; then
    export PATH="$candidate:$PATH"
    export RUSTUP_HOME="${RUSTUP_HOME:-/home/hj/.rustup}"
    export CARGO_HOME="${CARGO_HOME:-/home/hj/.cargo}"
    return 0 2>/dev/null || exit 0
  fi
done

return 0 2>/dev/null || exit 0
