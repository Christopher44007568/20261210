#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if command -v go >/dev/null 2>&1; then
  GO_BIN="go"
elif [[ -x /home/hj/go/bin/go ]]; then
  GO_BIN="/home/hj/go/bin/go"
else
  echo "Go 1.23+ is required" >&2
  exit 127
fi

export GOTOOLCHAIN=local
"$GO_BIN" fmt ./...
"$GO_BIN" vet ./...
"$GO_BIN" test ./... -count=1 "$@"
