#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RAW_DIR="$ROOT/corpus/raw"
FRAME_DIR="$ROOT/corpus/frames"
LZ4_BIN="${LZ4:-lz4}"
export CORPUS_ROOT="$ROOT"

mkdir -p "$RAW_DIR" "$FRAME_DIR"

python3 - <<'PY'
import os
from pathlib import Path
root = Path(os.environ["CORPUS_ROOT"]) / "corpus" / "raw"
root.mkdir(parents=True, exist_ok=True)
(root / "empty.bin").write_bytes(b"")
(root / "tiny.bin").write_bytes(b"hello lz4 frame\n" * 100)

patterns = bytes((i * 37 + 11) & 0xFF for i in range(128 * 1024))
repeated = (b"LZ4-frame-block-boundary-0123456789 " * 8192)
text = (b"The quick brown fox jumps over the lazy dog. " * 4096)
random_like = bytes((i * 1103515245 + 12345) >> 16 & 0xFF
                    for i in range(128 * 1024))
(root / "deterministic.bin").write_bytes(patterns + repeated + text + random_like)
large_pattern = b"LZ4 frame streaming boundary pattern 0123456789 ABCDEF\n"
large = (large_pattern * ((5 * 1024 * 1024 + len(large_pattern) - 1) //
                          len(large_pattern)))[:5 * 1024 * 1024]
(root / "deterministic-large.bin").write_bytes(large)
PY

"$LZ4_BIN" -f -q -z -BI -B4 --content-size -BX \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-ind-b4-size-bx.lz4"
"$LZ4_BIN" -f -q -z -BD -B4 -BX \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-link-b4-bx.lz4"
"$LZ4_BIN" -f -q -z -BI -B5 --content-size \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-ind-b5-size-crc.lz4"
"$LZ4_BIN" -f -q -z -BD -B5 --no-frame-crc \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-link-b5-nocrc.lz4"
"$LZ4_BIN" -f -q -z -BI -B6 -BX \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-ind-b6-bx.lz4"
"$LZ4_BIN" -f -q -z -BD -B6 --content-size \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-link-b6-size-crc.lz4"
"$LZ4_BIN" -f -q -z -BI -B7 -BX \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-ind-b7-bx.lz4"
"$LZ4_BIN" -f -q -z -BD -B7 \
  "$RAW_DIR/deterministic.bin" "$FRAME_DIR/det-link-b7-crc.lz4"
"$LZ4_BIN" -f -q -z -BI -B7 -BX \
  "$RAW_DIR/deterministic-large.bin" "$FRAME_DIR/large-ind-b7-bx.lz4"
"$LZ4_BIN" -f -q -z -BD -B7 -BX --content-size \
  "$RAW_DIR/deterministic-large.bin" "$FRAME_DIR/large-link-b7-bx-crc.lz4"
"$LZ4_BIN" -f -q -z \
  "$RAW_DIR/tiny.bin" "$FRAME_DIR/tiny-default.lz4"
"$LZ4_BIN" -f -q -z --content-size -BX \
  "$RAW_DIR/empty.bin" "$FRAME_DIR/empty-size-bx-crc.lz4"

python3 - <<'PY'
import os
import struct
from pathlib import Path
root = Path(os.environ["CORPUS_ROOT"]) / "corpus"
frames = root / "frames"

def skippable(index: int, payload: bytes) -> bytes:
    magic = 0x184D2A50 | index
    return struct.pack("<I", magic) + struct.pack("<I", len(payload)) + payload

main_frame = (frames / "det-link-b4-bx.lz4").read_bytes()
before = skippable(0, b"codex-lz4-corpus-before")
after = skippable(15, b"codex-lz4-corpus-after") + skippable(7, bytes(range(64)))
(frames / "skippable-around.lz4").write_bytes(before + main_frame + after)
(frames / "multi-frame.lz4").write_bytes(
    (frames / "det-ind-b7-bx.lz4").read_bytes() +
    (frames / "tiny-default.lz4").read_bytes())
PY

echo "Corpus generated under $FRAME_DIR"
find "$FRAME_DIR" -type f -printf '%f %s bytes\n' | sort
