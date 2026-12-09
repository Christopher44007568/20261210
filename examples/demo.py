#!/usr/bin/env python3
"""Runnable tour of the editbatch API on the five task stress categories.

Run: python3 examples/demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from editbatch import batch_score, batch_substring_score, levenshtein  # noqa: E402


def fmt_bytes(data: bytes, limit: int = 48) -> str:
    if len(data) <= limit:
        return repr(data)
    return f"{data[:limit]!r}...<{len(data)} bytes>"


def show(title, pairs, mode="prefix"):
    fn = batch_score if mode == "prefix" else batch_substring_score
    results = fn(pairs)
    print(f"\n== {title} ({mode}-end) ==")
    for (a, b), result in zip(pairs, results):
        print(f"  query={fmt_bytes(a):55s} target={fmt_bytes(b):60s} -> "
              f"score={result.score:>3d} end={result.end}")


def main() -> int:
    print(f"editbatch demo (python {sys.version.split()[0]})")

    show("empty strings", [(b"", b""), (b"", b"abc"), (b"abc", b"")])

    common = b"a" * 20 + b"prefix"
    show("long common prefix", [
        (common, common + b"-tail"),
        (common + b"xyz", common + b"xyw-margin"),
    ])

    show("binary input", [
        (bytes(range(256)), bytes(range(256))),
        (b"\x00\x00\x00", b"\x00\x00\x01"),
        (b"\xff\xfe\x00", b"\xff\xfd\x00"),
    ])

    show("tied optimal paths (earliest end wins)", [
        (b"a", b"ba"),
        (b"ab", b"xaby"),
        (b"\x00\x00\x00", b"\x00\x00\x01"),
    ])
    show("tied matches as substring (first occurrence end)", [
        (b"a", b"xaxa"),
        (b"a", b"ababa"),
    ], mode="substring")

    huge_target = b"a" * 300_000 + b"z" * 6 + b"a" * 300_000
    show("extreme length gap", [
        (b"z" * 6, huge_target),
        (b"a" * 10, b"b" * 100_000),
    ])
    window = batch_substring_score([(b"z" * 6, huge_target)])[0]
    print(f"  buried exact run via substring mode -> score={window.score} "
          f"end={window.end} (expected 0, 300006)")

    print("\nplain Levenshtein spot checks:")
    for a, b in [(b"kitten", b"sitting"), (b"", b"abc"),
                  (b"a" * 10, b"b" * 100_000)]:
        print(f"  Lev({a[:12]!r}..., {b[:12]!r}...) = {levenshtein(a, b)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
