#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
JAVAC_BIN="${JAVAC:-}"
if [[ -z "$JAVAC_BIN" ]]; then
  if command -v javac >/dev/null 2>&1; then
    JAVAC_BIN="$(command -v javac)"
  elif [[ -x /home/hj/tools/jdk21/bin/javac ]]; then
    JAVAC_BIN="/home/hj/tools/jdk21/bin/javac"
  else
    echo "error: javac not found; set JAVAC or install JDK 21" >&2
    exit 127
  fi
fi
OUT="$ROOT/build/java-fixtures"
mkdir -p "$OUT"
"$JAVAC_BIN" -parameters -d "$OUT" "$ROOT"/testdata/java/com/example/stream/*.java
echo "built Java fixtures in $OUT"
find "$OUT" -name '*.class' -printf '%p %s bytes\n'
