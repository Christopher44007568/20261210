#!/usr/bin/env bash
# Run the full mysqlproto test suite and the acceptance/benchmark gates.
# Usage: ./run_tests.sh [go test args...]   (extra args are passed to go test)
set -euo pipefail
cd "$(dirname "$0")"

GO_BIN="${GO:-}"
if [[ -z "$GO_BIN" ]]; then
  if command -v go >/dev/null 2>&1; then GO_BIN="go";
  elif [[ -x "$HOME/go/bin/go" ]]; then GO_BIN="$HOME/go/bin/go";
  elif [[ -x /home/hj/go/bin/go ]]; then GO_BIN="/home/hj/go/bin/go";
  elif [[ -x /usr/local/go/bin/go ]]; then GO_BIN="/usr/local/go/bin/go";
  else echo "go toolchain not found (need Go >= 1.21)"; exit 127; fi
fi
echo "Using $($GO_BIN version)"

echo "== gofmt =="
GOFMT="$(dirname "$GO_BIN")/gofmt"
if [[ -x "$GOFMT" ]]; then
  unformatted="$("$GOFMT" -l .)"
  if [[ -n "$unformatted" ]]; then echo "$unformatted"; echo "gofmt issues above"; exit 1; fi
  echo "gofmt clean"
else
  echo "gofmt binary not found next to $GO_BIN; skipping format check"
fi

echo "== go vet =="
"$GO_BIN" vet ./...

echo "== go test =="
"$GO_BIN" test -count=1 "$@" ./...

echo "== acceptance + benchmark =="
"$GO_BIN" run ./cmd/mysqlbench -accept -rows "${BENCH_ROWS:-2000000}" -block "${BENCH_BLOCK:-65536}"
