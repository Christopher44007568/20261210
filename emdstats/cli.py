"""Command line interface for emdstats.

Examples
--------

.. code-block:: bash

    python -m emdstats distance a.csv b.csv
    python -m emdstats distance a.json b.csv --raw
    cat a.csv | python -m emdstats distance - b.csv
    python -m emdstats merge shard-1.json shard-2.json shard-3.json

Input formats are auto-detected: JSON arrays/objects (including serialized
``Distribution`` summaries), CSV/TSV with optional ``value,weight`` columns,
and whitespace-separated numeric text.  Output is deterministic JSON.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from ._io import load_distribution, load_series, parse_numeric_text
from ._model import Distribution, merge_all
from . import __version__, engine_name


def _load_side(path: str, weights_path: Optional[str]) -> Distribution:
    if path == "-":
        text = sys.stdin.read()
        values, weights = parse_numeric_text(text)
        if weights_path is not None:
            _values, file_weights = load_series(weights_path)
            if file_weights is not None:
                weights = file_weights
        return Distribution(values, weights)
    if weights_path is not None:
        values, _ = load_series(path)
        _weights, external_weights = load_series(weights_path)
        weights = external_weights
        distribution = Distribution(values, weights)
        return distribution
    return load_distribution(path)


def _cmd_distance(args: argparse.Namespace) -> int:
    dist_a = _load_side(args.a, args.weights_a)
    dist_b = _load_side(args.b, args.weights_b)
    result = dist_a.emd(
        dist_b,
        normalize=not args.raw,
        engine=args.engine,
    )
    payload = result.to_dict()
    payload["tool"] = "emdstats"
    payload["version"] = __version__
    payload["cli_engine"] = engine_name()
    if args.pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    summaries: List[Distribution] = []
    for path in args.paths:
        if path.endswith(".json"):
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("format") == "emdstats.tracker/1":
                summaries.append(Distribution.from_dict(data["a"]))
                summaries.append(Distribution.from_dict(data["b"]))
                continue
            if isinstance(data, dict) and data.get("format") == "emdstats.distribution/1":
                summaries.append(Distribution.from_dict(data))
                continue
        summaries.append(load_distribution(path))
    merged = merge_all(summaries)
    payload = merged.to_dict()
    payload["tool"] = "emdstats"
    payload["version"] = __version__
    if args.pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m emdstats",
        description="Deterministic 1-D earth mover's distance for two empirical distributions.",
    )
    parser.add_argument("--version", action="version", version=f"emdstats {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    distance = sub.add_parser("distance", help="compute EMD between two sample files")
    distance.add_argument("a", help="first distribution file (or '-' for stdin)")
    distance.add_argument("b", help="second distribution file")
    distance.add_argument("--weights-a", default=None, help="optional weights file for A")
    distance.add_argument("--weights-b", default=None, help="optional weights file for B")
    distance.add_argument("--raw", action="store_true", help="use raw mass scale instead of normalizing")
    distance.add_argument(
        "--engine",
        choices=("auto", "python", "native"),
        default="auto",
        help="compute backend (default: native C kernel if available, else pure Python)",
    )
    distance.add_argument("--pretty", action="store_true", help="pretty-print JSON")
    distance.set_defaults(func=_cmd_distance)

    merge = sub.add_parser("merge", help="merge summary/sample files into one canonical summary")
    merge.add_argument("paths", nargs="+", help="summary JSON or sample files (each is a shard)")
    merge.add_argument("--pretty", action="store_true", help="pretty-print JSON")
    merge.set_defaults(func=_cmd_merge)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"emdstats: error: {exc}", file=sys.stderr)
        return 2
