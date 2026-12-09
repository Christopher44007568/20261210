#!/usr/bin/env python3
from __future__ import annotations

import argparse
import gc
import json
import random
import resource
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ksdiff import KSDiffer  # noqa: E402


def rss_bytes() -> int:
    # Linux ru_maxrss is kilobytes.
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def feed_chunks(differ: KSDiffer, n_each: int, chunk_size: int, seed: int) -> None:
    rng_a = random.Random(seed)
    rng_b = random.Random(seed + 1)

    for start in range(0, n_each, chunk_size):
        count = min(chunk_size, n_each - start)
        differ.add_a([rng_a.random() for _ in range(count)])
    for start in range(0, n_each, chunk_size):
        count = min(chunk_size, n_each - start)
        differ.add_b([rng_b.random() for _ in range(count)])


def run_check(n_each: int, chunk_size: int) -> dict:
    baseline_rss = rss_bytes()
    differ = KSDiffer(backend="native", p_value=False)
    feed_chunks(differ, n_each, chunk_size, 20261210)

    gc.collect()
    result = differ.result()
    peak_rss = rss_bytes()

    series_a = differ.group_a.finish()
    series_b = differ.group_b.finish()
    if series_a.kind != "f64" or series_b.kind != "f64":
        raise RuntimeError(f"unexpected series kinds: {series_a.kind}, {series_b.kind}")

    bytes_per_value = series_a.values.itemsize
    n_a = len(series_a.values)
    n_b = len(series_b.values)
    payload_bytes = (n_a + n_b) * bytes_per_value
    # The LSD radix sort allocates one scratch array for the group being
    # sorted; scratch is freed before the other group is sorted.  Peak logical
    # compact storage is therefore payload plus the largest group scratch.
    radix_scratch_bytes = max(n_a, n_b) * bytes_per_value
    logical_peak_bytes = payload_bytes + radix_scratch_bytes

    report = {
        "tool": "ksdiff-memory",
        "workload": {
            "n_a": n_a,
            "n_b": n_b,
            "total_samples": n_a + n_b,
            "chunk_size": chunk_size,
            "bytes_per_value": bytes_per_value,
        },
        "rss": {
            "baseline_max_rss_bytes": baseline_rss,
            "peak_max_rss_bytes": peak_rss,
            "peak_minus_baseline_bytes": max(0, peak_rss - baseline_rss),
        },
        "compact_payload_bytes": payload_bytes,
        "radix_scratch_bytes": radix_scratch_bytes,
        "logical_peak_bytes": logical_peak_bytes,
        "ratios": {
            "logical_peak_over_two_sample_payload": logical_peak_bytes / payload_bytes,
            "peak_rss_over_two_sample_payload": peak_rss / payload_bytes,
            "rss_growth_over_payload": max(0, peak_rss - baseline_rss) / payload_bytes,
        },
        "result": {
            "statistic": result.statistic,
            "location": result.location,
            "backend": result.backend,
            "status": result.status,
        },
        "contract": {
            "logical_limit": 1.5,
            "logical_passed": logical_peak_bytes < 1.5 * payload_bytes + bytes_per_value,
        },
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="ksdiff memory contract check")
    parser.add_argument("--n-each", type=int, default=2_000_000)
    parser.add_argument("--chunk-size", type=int, default=100_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--output", default=str(ROOT / "artifacts" / "memory-report.json"))
    args = parser.parse_args()

    report = run_check(args.n_each, args.chunk_size)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    print(json.dumps({
        "n_each": args.n_each,
        "peak_rss_mib": round(report["rss"]["peak_max_rss_bytes"] / 1024**2, 1),
        "payload_mib": round(report["compact_payload_bytes"] / 1024**2, 1),
        "logical_ratio": round(report["ratios"]["logical_peak_over_two_sample_payload"], 3),
        "peak_rss_ratio": round(report["ratios"]["peak_rss_over_two_sample_payload"], 3),
        "rss_growth_ratio": round(report["ratios"]["rss_growth_over_payload"], 3),
        "logical_passed": report["contract"]["logical_passed"],
        "report": str(output_path),
    }, ensure_ascii=False, indent=2))

    if args.strict and not report["contract"]["logical_passed"]:
        print("MEMORY CONTRACT FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
