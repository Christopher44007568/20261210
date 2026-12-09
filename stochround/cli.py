"""Command-line helpers: stable fingerprint for rerun checks and native build."""

from __future__ import annotations

import argparse
import json

from .acceptance import canonical_fingerprint
from .native import build_native


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stochround")
    sub = parser.add_subparsers(dest="command", required=True)

    fp = sub.add_parser("fingerprint", help="print a stable run fingerprint")
    fp.add_argument("--seed", type=int, default=20261210)
    fp.add_argument("--n", type=int, default=256)
    fp.add_argument("--steps", type=int, default=12)
    fp.add_argument("--accum", type=int, default=4)
    fp.add_argument("--mantissa-bits", type=int, default=23)

    build = sub.add_parser("build-native", help="compile the C kernel")
    build.add_argument("--verbose", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "fingerprint":
        result = canonical_fingerprint(
            seed=args.seed, n=args.n, steps=args.steps, accum=args.accum,
            mantissa_bits=args.mantissa_bits)
        print(json.dumps(result, sort_keys=True))
        return 0
    if args.command == "build-native":
        path = build_native(verbose=args.verbose)
        print(f"built {path}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
