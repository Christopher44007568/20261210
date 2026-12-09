#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

GO_BIN="${GO:-}"
if [[ -z "$GO_BIN" ]]; then
	if command -v go >/dev/null 2>&1; then
		GO_BIN=go
	elif [[ -x /home/hj/go/bin/go ]]; then
		GO_BIN=/home/hj/go/bin/go
	elif [[ -x /usr/local/go/bin/go ]]; then
		GO_BIN=/usr/local/go/bin/go
	fi
fi
if [[ -z "$GO_BIN" ]]; then
	echo "go toolchain not found" >&2
	exit 127
fi

"$GO_BIN" fmt ./...
"$GO_BIN" vet ./...
"$GO_BIN" test -count=1 ./...
"$GO_BIN" run ./cmd/amqpbench -accept -runs 3 -report artifacts/benchmark-report.json
