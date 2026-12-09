#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -f "$HOME/.cargo/env" ]]; then
  # shellcheck disable=SC1090
  source "$HOME/.cargo/env"
fi

if ! command -v cargo >/dev/null 2>&1; then
  if [[ -f "$HOME/.cargo/env" ]]; then
    # shellcheck disable=SC1090
    source "$HOME/.cargo/env"
  fi
fi

MODE="${1:-formal}"
case "$MODE" in
  quick)
    cargo run --release --bin bitbatch-acceptance -- --quick
    ;;
  formal)
    cargo run --release --bin bitbatch-bench -- \
      --json artifacts/benchmark-result.json \
      --assert-speedup 12
    ;;
  acceptance)
    cargo run --release --bin bitbatch-acceptance
    ;;
  *)
    echo "usage: scripts/bench.sh [quick|formal|acceptance]" >&2
    exit 2
    ;;
esac
