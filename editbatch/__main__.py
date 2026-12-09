"""Tiny command-line smoke entry: ``python -m editbatch selftest``."""

from __future__ import annotations

import json
import sys

from . import __version__, batch_score, levenshtein, native_version


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print("usage: python -m editbatch selftest")
        print("       python -m editbatch version")
        return 0
    command = args[0]
    if command == "version":
        print(f"editbatch {__version__} native {native_version()}")
        return 0
    if command == "selftest":
        cases = [
            (b"", b""),
            (b"", b"abc"),
            (b"abc", b""),
            (b"abc", b"abc"),
            (b"a", b"ba"),
            (b"\x00\x01\xff", b"\x00\x02\xff"),
        ]
        results = batch_score(cases)
        payload = [
            {"query": a.hex(), "target": b.hex(),
             "score": r.score, "end": r.end,
             "levenshtein": levenshtein(a, b)}
            for (a, b), r in zip(cases, results)
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
