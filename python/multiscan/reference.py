"""Independent naive per-pattern reference scan.

This is the acceptance oracle: for every pattern id it performs an exhaustive
overlapping slide with ``bytes.find`` (advancing by one after each hit), then
sorts the combined hits with the canonical key
``(start asc, length desc, pid asc)``.

The C core is differential-tested against this implementation over thousands
of randomized and hand-built cases. The reference is deliberately simple and
slow; it is never used in the hot path.
"""
from __future__ import annotations

from typing import Iterable, Sequence

SENSITIVE = 0
INSENSITIVE = 1

_INSENSITIVE_TOKENS = {
    "i", "ic", "ignore-case", "ignore_case", "insensitive",
    "case-insensitive", "case_insensitive", "1", "true", "yes",
}


def normalize_case_mode(mode) -> int:
    if isinstance(mode, bool):
        return INSENSITIVE if mode else SENSITIVE
    if isinstance(mode, int):
        if mode in (SENSITIVE, INSENSITIVE):
            return mode
        raise ValueError(f"invalid case mode: {mode!r}")
    if isinstance(mode, str):
        token = mode.strip().lower()
        if token in _INSENSITIVE_TOKENS:
            return INSENSITIVE
        if token in {"s", "cs", "sensitive", "case-sensitive",
                      "case_sensitive", "0", "false", "no"}:
            return SENSITIVE
    raise ValueError(f"invalid case mode: {mode!r}")


def to_bytes(text) -> bytes:
    if isinstance(text, bytes):
        return text
    if isinstance(text, str):
        return text.encode("utf-8")
    if isinstance(text, (bytearray, memoryview)):
        return bytes(text)
    raise TypeError(f"pattern/text must be bytes or str, got {type(text)!r}")


def normalize_patterns(patterns: Iterable,
                       default_ignore_case: bool = False) -> list[tuple[bytes, int]]:
    """Normalize a pattern collection into ``(bytes, case_mode)`` pairs.

    Each item may be ``bytes``/``str`` (uses ``default_ignore_case``) or a
    ``(text, case)`` tuple where ``case`` is a bool, int (0/1) or a short
    string such as ``"i"``/``"sensitive"``.
    """
    default_mode = INSENSITIVE if default_ignore_case else SENSITIVE
    specs: list[tuple[bytes, int]] = []
    for item in patterns:
        if isinstance(item, tuple):
            if len(item) != 2:
                raise ValueError("pattern tuple must be (text, case_mode)")
            text, mode = item
            specs.append((to_bytes(text), normalize_case_mode(mode)))
        else:
            specs.append((to_bytes(item), default_mode))
    return specs


def canonical_sort(hits: Sequence[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """Sort ``(pid, start, end)`` hits with the canonical comparator."""
    return sorted(hits, key=lambda h: (h[1], -(h[2] - h[1]), h[0]))


def reference_scan(patterns: Iterable, data,
                   default_ignore_case: bool = False) -> list[tuple[int, int, int]]:
    """Exhaustive per-pattern overlapping reference scan.

    Returns canonically ordered ``(pattern_id, start, end)`` tuples with
    0-based half-open byte offsets. Case-insensitive comparison folds ASCII
    A-Z only, matching ``bytes.lower()`` and the C core's fold table; all
    other bytes (including NUL and UTF-8 continuation bytes) compare exactly.
    """
    specs = normalize_patterns(patterns, default_ignore_case)
    hay_raw = to_bytes(data)
    hay_folded = hay_raw.lower()
    hits: list[tuple[int, int, int]] = []

    for pid, (pattern, mode) in enumerate(specs):
        if mode == INSENSITIVE:
            needle = pattern.lower()
            hay = hay_folded
        else:
            needle = pattern
            hay = hay_raw

        plen = len(pattern)
        if plen == 0:
            # An empty pattern matches at every offset 0..len(data).
            for pos in range(len(hay_raw) + 1):
                hits.append((pid, pos, pos))
            continue

        search_from = 0
        while True:
            idx = hay.find(needle, search_from)
            if idx < 0:
                break
            hits.append((pid, idx, idx + plen))
            search_from = idx + 1  # slide by one: keep overlapping hits

    return canonical_sort(hits)
