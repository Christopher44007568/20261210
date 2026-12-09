#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

GO_BIN="${GO:-}"
if [[ -z "$GO_BIN" ]]; then
  if command -v go >/dev/null 2>&1; then
    GO_BIN="$(command -v go)"
  elif [[ -x /home/hj/go/bin/go ]]; then
    GO_BIN="/home/hj/go/bin/go"
  elif [[ -x /usr/local/go/bin/go ]]; then
    GO_BIN="/usr/local/go/bin/go"
  else
    echo "error: Go toolchain not found (Go 1.23+ required)" >&2
    exit 127
  fi
fi
GO_DIR="$(dirname "$GO_BIN")"
export PATH="$GO_DIR:$PATH"

echo "== Go version =="
"$GO_BIN" version

echo "== gofmt =="
unformatted="$(gofmt -l *.go classgen cmd/jclass cmd/classgen cmd/jclassbatch cmd/jclassbench)"
if [[ -n "$unformatted" ]]; then
  echo "gofmt required for:" >&2
  echo "$unformatted" >&2
  exit 1
fi

echo "== go vet =="
"$GO_BIN" vet ./...

echo "== unit and gate tests =="
"$GO_BIN" test ./... -count=1

echo "== build CLIs =="
mkdir -p bin artifacts
"$GO_BIN" build -o bin/jclass ./cmd/jclass
"$GO_BIN" build -o bin/classgen ./cmd/classgen
"$GO_BIN" build -o bin/jclassbatch ./cmd/jclassbatch
"$GO_BIN" build -o bin/jclassbench ./cmd/jclassbench

echo "== generated rich fixture smoke =="
./bin/classgen rich -out artifacts/rich-generated.class
./bin/jclass artifacts/rich-generated.class > artifacts/rich-report.json
python3 - <<'PY'
import json
from pathlib import Path
report = json.loads(Path("artifacts/rich-report.json").read_text())
assert report.get("error") is None, report.get("error")
assert report["class_name"] == "com/example/stream/RichExample"
assert len(report["fields"]) == 4
assert len(report["methods"]) == 4
assert len(report["attributes"]) == 7
assert report["stats"]["unknown_attribute_count"] == 2
print("rich smoke OK:", report["class_name"], len(report["references"]), "references")
PY

echo "== optional JDK corpus reference oracle =="
CORPUS_DIR="${JCLASS_CORPUS_DIR:-/tmp/jdk-classes-0119}"
if [[ -d "$CORPUS_DIR" ]]; then
  JCLASS_CORPUS_DIR="$CORPUS_DIR" "$GO_BIN" test . -run TestJDKCorpusReferenceOffsets -count=1
  ./bin/jclassbatch -dir "$CORPUS_DIR" -max-errors 100 -out artifacts/jdk-corpus-report.json
else
  echo "skip corpus: set JCLASS_CORPUS_DIR or extract a JDK image to $CORPUS_DIR"
fi

echo "ALL CHECKS PASSED"
