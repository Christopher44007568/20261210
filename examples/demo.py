#!/usr/bin/env python3
"""Minimal multiscan demo: overlap, longest-first ordering, case rules,
binary-safe offsets and dynamic pattern updates."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "python"))

from multiscan import Scanner, reference_scan


def main() -> None:
    patterns = [
        b"a",            # pid 0
        b"ab",           # pid 1
        b"abc",          # pid 2
        (b"ABC", "i"),   # pid 3, ASCII case-insensitive
        b"\x00key",      # pid 4, binary-safe
    ]
    data = b"abc ABC\x00key ab"

    scanner = Scanner(patterns)
    hits = scanner.scan(data)
    print("input:", data)
    print("canonical hits (pid, start, end):")
    for hit in hits:
        print(f"  pid={hit.pid} [{hit.start}:{hit.end}] "
              f"text={data[hit.start:hit.end]!r}")

    assert [tuple(h) for h in hits] == reference_scan(patterns, data)

    scanner.update([b"xyz", (b"XYZ", "i")])
    print("after update generation", scanner.generation,
          "->", [tuple(h) for h in scanner.scan(b"xyz XYZ")])
    scanner.close()


if __name__ == "__main__":
    main()
