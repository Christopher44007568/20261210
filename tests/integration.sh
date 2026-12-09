#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLI="$ROOT/build/crc32c"

if [[ ! -x "$CLI" ]]; then
    echo "error: $CLI is not built; run 'make cli' first" >&2
    exit 127
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

python3 - "$TMP/payload.bin" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
length = 200_003
path.write_bytes(
    bytes((index * 73 + (index >> 3) * 17 + (index & 255) * 3) & 0xFF
          for index in range(length))
)
PY

PAYLOAD="$TMP/payload.bin"
EXPECTED="$("$CLI" hash "$PAYLOAD" | awk '{print $1}')"
[[ "$EXPECTED" =~ ^[0-9a-f]{8}$ ]]

: > "$TMP/empty.bin"
EMPTY_RESULT="$("$CLI" hash "$TMP/empty.bin" | awk '{print $1}')"
[[ "$EMPTY_RESULT" == "00000000" ]]
"$CLI" verify "$TMP/empty.bin" --expected 00000000 >/dev/null

if "$CLI" verify "$PAYLOAD" --expected 00000000 >/dev/null 2>&1; then
    echo "error: incorrect expected CRC was accepted" >&2
    exit 1
fi

for cut in 0 1 2 7 8 9 31 32 63 64 127 128 255 256 4095 4096 4097 \
            65535 65536 100000 200002 200003; do
    checkpoint="$TMP/checkpoint-$cut.bin"
    chunk_size=$(((cut % 19) + 1))
    "$CLI" checkpoint "$PAYLOAD" --limit "$cut" --output "$checkpoint" \
        --chunk-size "$chunk_size" >/dev/null
    resumed="$("$CLI" resume "$PAYLOAD" --checkpoint "$checkpoint" \
        --chunk-size 4096)"
    if [[ "$resumed" != "$EXPECTED" ]]; then
        echo "error: resume cut=$cut produced $resumed, expected $EXPECTED" >&2
        exit 1
    fi
done

BAD_CHECKPOINT="$TMP/bad-checkpoint.bin"
"$CLI" checkpoint "$PAYLOAD" --limit 12345 --output "$BAD_CHECKPOINT" >/dev/null
python3 - "$BAD_CHECKPOINT" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
data = bytearray(path.read_bytes())
data[17] ^= 0x80
path.write_bytes(data)
PY
if "$CLI" resume "$PAYLOAD" --checkpoint "$BAD_CHECKPOINT" >/dev/null 2>&1; then
    echo "error: corrupted checkpoint was accepted" >&2
    exit 1
fi

CORRUPT_DATA="$TMP/corrupt-payload.bin"
cp "$PAYLOAD" "$CORRUPT_DATA"
python3 - "$CORRUPT_DATA" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
data = bytearray(path.read_bytes())
data[12345] ^= 0x01
path.write_bytes(data)
PY
set +e
CORRUPT_OUTPUT="$("$CLI" verify "$CORRUPT_DATA" --expected "$EXPECTED" 2>&1)"
CORRUPT_RC=$?
set -e
[[ "$CORRUPT_RC" -eq 3 ]]
[[ "$CORRUPT_OUTPUT" == MISMATCH* ]]

STDIN_RESULT="$(printf '123456789' | "$CLI" hash -)"
[[ "$STDIN_RESULT" == "e3069283" ]]

SPARSE="$TMP/sparse-5gib-plus-one.bin"
truncate -s 5368709121 "$SPARSE"
LONG_EXPECTED="$("$CLI" hash "$SPARSE" --chunk-size 1048576 | awk '{print $1}')"
LONG_CHECKPOINT="$TMP/long-checkpoint.bin"
"$CLI" checkpoint "$SPARSE" --limit 4294967297 --output "$LONG_CHECKPOINT" \
    --chunk-size 1048576 >/dev/null
LONG_RESUMED="$("$CLI" resume "$SPARSE" --checkpoint "$LONG_CHECKPOINT" \
    --chunk-size 1048576)"
[[ "$LONG_RESUMED" == "$LONG_EXPECTED" ]]

echo "integration passed: arbitrary cuts/process recovery, empty, corruption status, stdin, 5GiB offset"
