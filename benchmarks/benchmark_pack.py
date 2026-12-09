#!/usr/bin/env python3
"""Throughput and chain-memory benchmarks for pack_indexer."""

from __future__ import annotations

import argparse
import json
import random
import resource
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pack_indexer.repository import index_pack
from tests.pack_factory import PackBuilder, literal_delta


def deterministic_bytes(size: int, seed: int = 20261210) -> bytes:
    return random.Random(seed).randbytes(size)


def build_throughput_pack(directory: Path, size_mb: int, chain_count: int) -> Path:
    builder = PackBuilder(directory, "throughput")
    large_content = deterministic_bytes(size_mb * 1024 * 1024)
    builder.add_root("blob", large_content)
    previous = large_content
    for index in range(chain_count):
        target = bytearray(previous[: min(len(previous), 256 * 1024)])
        target[index % len(target)] ^= 1 + (index % 250)
        target = bytes(target)
        delta = literal_delta(len(previous) if index == 0 else len(previous), target)
        builder.add_ofs_delta("blob", target, index, delta=delta)
        previous = target
    built = builder.build()
    return built.pack_path


def run_throughput(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="pack-index-bench-") as temp_name:
        directory = Path(temp_name)
        pack_path = build_throughput_pack(directory, args.size_mb, args.chain)
        pack_bytes = pack_path.stat().st_size

        for warm in range(args.warmup):
            index_pack(pack_path)

        timings = []
        report = None
        for _ in range(args.iterations):
            started = time.perf_counter()
            report = index_pack(pack_path)
            timings.append(time.perf_counter() - started)

        elapsed = min(timings)
        throughput = pack_bytes / elapsed / 1_000_000
        result = {
            "mode": "throughput",
            "pack_path": str(pack_path),
            "pack_bytes": pack_bytes,
            "pack_mb_decimal": round(pack_bytes / 1_000_000, 3),
            "size_mb_requested": args.size_mb,
            "chain_objects": args.chain,
            "iterations": args.iterations,
            "min_elapsed_seconds": round(elapsed, 6),
            "throughput_mb_per_second": round(throughput, 3),
            "report_recovery_seconds": round(report.elapsed_seconds, 6) if report else None,
            "report_throughput_mb_per_second": round(
                report.throughput_mb_per_second, 3
            ) if report else None,
            "max_object_length": report.max_object_length if report else None,
            "max_rss_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "threshold_mb_per_second": 120,
            "passed": throughput >= 120,
        }
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["passed"] or not args.require_threshold else 1


def run_chain(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="pack-chain-bench-") as temp_name:
        directory = Path(temp_name)
        builder = PackBuilder(directory, "long-chain")
        previous = bytes((index % 251 for index in range(args.object_bytes)))
        builder.add_root("blob", previous)
        for index in range(1, args.length + 1):
            prefix = index.to_bytes(8, "big")
            body_length = max(0, args.object_bytes - len(prefix))
            current = prefix + bytes(
                (index + offset * 7 + index // 17) % 251
                for offset in range(body_length)
            )
            delta = literal_delta(len(previous), current)
            builder.add_ofs_delta("blob", current, index - 1, delta=delta)
            previous = current
        built = builder.build()
        pack_bytes = built.pack_path.stat().st_size

        tracemalloc.start()
        started = time.perf_counter()
        report = index_pack(built.pack_path)
        elapsed = time.perf_counter() - started
        _, peak_python = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        result = {
            "mode": "chain",
            "chain_length": args.length,
            "object_bytes": args.object_bytes,
            "pack_bytes": pack_bytes,
            "object_count": len(report.records),
            "max_chain_depth": report.records[-1].chain_depth,
            "elapsed_seconds": round(elapsed, 6),
            "pack_throughput_mb_per_second": round(
                pack_bytes / elapsed / 1_000_000, 3
            ),
            "python_peak_allocated_bytes": peak_python,
            "python_peak_mb": round(peak_python / 1024 / 1024, 3),
            "max_object_length": report.max_object_length,
            "max_rss_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        }
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="mode", required=True)

    throughput = subparsers.add_parser("throughput")
    throughput.add_argument("--size-mb", type=int, default=64)
    throughput.add_argument("--chain", type=int, default=8)
    throughput.add_argument("--iterations", type=int, default=1)
    throughput.add_argument("--warmup", type=int, default=0)
    throughput.add_argument("--require-threshold", action="store_true")
    throughput.set_defaults(func=run_throughput)

    chain = subparsers.add_parser("chain")
    chain.add_argument("--length", type=int, default=20000)
    chain.add_argument("--object-bytes", type=int, default=256)
    chain.set_defaults(func=run_chain)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
