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

"$GO_BIN" run ./cmd/amqpbench -accept -runs 3 -report artifacts/benchmark-report.json "$@"
