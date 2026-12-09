"""``python -m multiscan`` — thin Python CLI over the native core."""
from __future__ import annotations

import argparse
import json
import sys

from .api import Scanner


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m multiscan")
    parser.add_argument("command", nargs="?", default="scan", choices=["scan"])
    parser.add_argument("--patterns", required=True)
    parser.add_argument("--input", default="-")
    parser.add_argument("--ignore-case", "-i", action="store_true")
    parser.add_argument("--format", choices=["tsv", "json"], default="tsv")
    args = parser.parse_args(argv)

    with open(args.patterns, "rb") as f:
        pattern_blob = f.read()
    patterns = pattern_blob.split(b"\n")
    if patterns and patterns[-1] == b"":
        patterns.pop()

    if args.input == "-":
        data = sys.stdin.buffer.read()
    else:
        with open(args.input, "rb") as f:
            data = f.read()

    with Scanner(patterns, ignore_case=args.ignore_case) as sc:
        hits = sc.scan(data)

    if args.format == "json":
        print(json.dumps({"hits": [[h.pid, h.start, h.end] for h in hits]}))
    else:
        for h in hits:
            print(f"{h.pid}\t{h.start}\t{h.end}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
