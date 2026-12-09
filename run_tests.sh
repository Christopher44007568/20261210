#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

GO_BIN="${GO:-}"
if [[ -z "$GO_BIN" ]]; then
  if command -v go >/dev/null 2>&1; then
    GO_BIN="go"
  elif [[ -x /home/hj/go/bin/go ]]; then
    GO_BIN="/home/hj/go/bin/go"
  elif [[ -x /usr/local/go/bin/go ]]; then
    GO_BIN="/usr/local/go/bin/go"
  else
    echo "go toolchain not found" >&2
    exit 127
  fi
fi
GO_PATH="$(command -v "$GO_BIN")"
GOFMT="$(dirname "$GO_PATH")/gofmt"

echo "== $($GO_BIN version) =="
unformatted="$("$GOFMT" -l .)"
if [[ -n "$unformatted" ]]; then
  echo "gofmt issues:"
  echo "$unformatted"
  exit 1
fi
echo "gofmt clean"

echo "== go vet =="
"$GO_BIN" vet ./...

echo "== go test =="
"$GO_BIN" test -count=1 "$@" ./...
