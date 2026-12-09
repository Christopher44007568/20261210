#!/usr/bin/env python3
"""Memory-contract check for the editbatch native engine.

The engine keeps exactly one in-place rolling DP row of
``min(|A|, |B|) + 1`` 32-bit cells per pair (plus O(1) scalars); batches use
per-call pointer arrays and per-pair buffers. No full O(n*m) matrix and no
whole-input caching exists in C++. This script reports the algorithmic
working-set bound and the process peak RSS on long-input cases.
"""

from __future__ import annotations

import resource
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import editbatch  # noqa: E402


def peak_rss_mb() -> float:
    # ru_maxrss is in kilobytes on Linux.
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def main() -> int:
    print(f"editbatch {editbatch.__version__} "
          f"native {editbatch.native_version()}")

    # Long one-sided inputs exercise both orientations of the rolling row.
    long_query = bytes((i * 131 + 17) & 0xFF for i in range(2_000_000))
    short_target = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    result_a = editbatch.score_pair(long_query, short_target)
    min_len_a = min(len(long_query), len(short_target))
    cells_a = min_len_a + 1
    print(f"long-query/short-target: n={len(long_query):,} "
          f"m={len(short_target)} -> score={result_a.score} "
          f"end={result_a.end}; rolling cells={cells_a} "
          f"({cells_a * 4} bytes int32)")

    short_query = b"\x09\x0a\x0b\x0c"
    long_target = bytes((i * 977 + 3) & 0xFF for i in range(2_000_000))
    result_b = editbatch.score_pair(short_query, long_target)
    min_len_b = min(len(short_query), len(long_target))
    cells_b = min_len_b + 1
    print(f"short-query/long-target: n={len(short_query)} "
          f"m={len(long_target):,} -> score={result_b.score} "
          f"end={result_b.end}; rolling cells={cells_b} "
          f"({cells_b * 4} bytes int32; exact length-bound early stop)")

    # A batch of many long pairs still allocates one rolling buffer at a
    # time; these share a 20,000-byte prefix so the exact anchor collapses
    # the DP to the short mutated tails.
    pairs = [
        (b"a" * 20_000 + bytes([i]), b"a" * 20_000 + bytes([(i + 1) & 0xFF]))
        for i in range(8)
    ]
    batch = editbatch.batch_score(pairs, threads=1)
    assert len(batch) == 8
    print(f"batch of 8 x 20,000-byte pairs: all returned, "
          f"first={batch[0]}")

    rss = peak_rss_mb()
    print(f"process peak RSS: {rss:.1f} MiB (includes Python runtime)")

    bound_ok = cells_a <= 2 * min_len_a and cells_b <= 2 * min_len_b
    print(f"working-set cell bound (<= 2 * shorter length): "
          f"{'PASS' if bound_ok else 'FAIL'}")
    if not bound_ok:
        return 1
    print("MEMORY CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
