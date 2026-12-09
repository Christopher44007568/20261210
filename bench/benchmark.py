#!/usr/bin/env python3
from __future__ import annotations

import argparse
import array
import json
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from frequent_candidates import FrequentCandidateSummary  # noqa: E402


def make_keys(count: int, domain: int, workload: str, seed: int) -> array.array:
    rng = random.Random(seed)
    keys = array.array("Q")
    append = keys.append

    if workload == "uniform":
        for _ in range(count):
            append(rng.getrandbits(64) % domain)
    elif workload == "zipf":
        hot_domain = min(64, domain)
        for _ in range(count):
            if rng.random() < 0.80:
                append(rng.randrange(hot_domain))
            else:
                append(hot_domain + rng.randrange(max(1, domain - hot_domain)))
    elif workload == "burst":
        for index in range(count):
            if index % 100_000 == 0:
                append(9_000_000_007)
            else:
                append(rng.getrandbits(64) % domain)
    else:
        raise ValueError(f"unknown workload: {workload}")
    return keys


def run_round(keys: array.array, slots: int) -> tuple[float, int, int]:
    summary = FrequentCandidateSummary(candidate_slots=slots, key_kind="uint64")
    start = time.perf_counter()
    summary.update_many(keys)
    elapsed = time.perf_counter() - start
    candidate_count = summary.candidate_count
    total = summary.total_updates
    summary.close()
    return len(keys) / elapsed, candidate_count, total


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark frequent-candidate Python API")
    parser.add_argument("--n", type=int, default=10_000_000)
    parser.add_argument("--slots", type=int, default=512)
    parser.add_argument("--domain", type=int, default=1_000_000)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--workload", choices=("uniform", "zipf", "burst"), default="uniform")
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--gate", type=float, default=10_000_000.0)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "benchmark_report.json")
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    keys = make_keys(args.n, args.domain, args.workload, args.seed)
    rates = []
    candidates = 0
    total = 0
    for _ in range(args.rounds):
        rate, candidates, total = run_round(keys, args.slots)
        rates.append(rate)

    report = {
        "tool": "frequent_candidates.benchmark",
        "workload": args.workload,
        "updates": args.n,
        "slots": args.slots,
        "domain": args.domain,
        "rounds": args.rounds,
        "rates_per_second": rates,
        "median_rate_per_second": statistics.median(rates),
        "gate_per_second": args.gate,
        "candidates": candidates,
        "total_updates": total,
        "passed": statistics.median(rates) >= args.gate,
    }
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
