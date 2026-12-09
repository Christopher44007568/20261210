"""Honest throughput and storage benchmark for the update hot path.

Measures the public ``InformationStats.update(x, y)`` API in a plain Python
loop (no C extension, no batched shortcut).  Two workloads are reported:

* ``streaming_common``: a bounded, repeatedly seen category set (the typical
  high-rate streaming case); the acceptance gate is the median rate here.
* ``rare_heavy``: every pair is distinct for most of the run (millions of
  real categories), exercising sparse storage growth and rare counts.

Run::

    python3 -m infostat.benchmark --check
    python3 -m infostat.benchmark --n 5000000 --reps 5 --json artifacts/benchmark_report.json
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from .core import InformationStats

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT = REPO_ROOT / "artifacts" / "benchmark_report.json"

# The delivery brief requires sustained update throughput >= 5,000,000/s.
THROUGHPUT_GATE_MPS = 5.0


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def build_labels(n: int, workload: str) -> tuple[list[int], list[int]]:
    """Pre-generate deterministic label arrays outside the timed region."""
    if workload == "streaming_common":
        x_labels = [i % 2000 for i in range(n)]
        y_labels = [(i * 2654435761 + 12345) % 5000 for i in range(n)]
    elif workload == "large_vocab":
        import random

        rng = random.Random(20261210)
        x_labels = [rng.randrange(2000) for _ in range(n)]
        y_labels = [rng.randrange(2000) for _ in range(n)]
    elif workload == "rare_heavy":
        modulus = 2_000_000
        x_labels = [i % modulus for i in range(n)]
        y_labels = [(i * 7 + 1) % modulus for i in range(n)]
    else:
        raise ValueError(f"unknown workload {workload!r}")
    return x_labels, y_labels


def time_workload(n: int, workload: str, reps: int, gate_mps: float | None = THROUGHPUT_GATE_MPS) -> dict[str, Any]:
    x_labels, y_labels = build_labels(n, workload)
    rates: list[float] = []
    final_stats: InformationStats | None = None
    for _ in range(reps):
        stats = InformationStats()
        start = time.perf_counter()
        for index in range(n):
            stats.update(x_labels[index], y_labels[index])
        elapsed = time.perf_counter() - start
        rates.append(n / elapsed)
        final_stats = stats
    assert final_stats is not None
    return {
        "workload": workload,
        "updates_per_run": n,
        "repetitions": reps,
        "rates_mps": [round(rate / 1e6, 4) for rate in rates],
        "median_mps": round(statistics.median(rates) / 1e6, 4),
        "min_mps": round(min(rates) / 1e6, 4),
        "max_mps": round(max(rates) / 1e6, 4),
        "distinct_pairs": final_stats.category_count(),
        "total_weight": final_stats.total,
        "state_bytes_estimate": final_stats.state_bytes_estimate(),
        "gate_mps": gate_mps,
        "gate_passed": (
            statistics.median(rates) / 1e6 >= gate_mps if gate_mps is not None else None
        ),
    }


def run_suite(n: int = 2_000_000, reps: int = 3) -> dict[str, Any]:
    common = time_workload(n, "streaming_common", reps)
    large_vocab = time_workload(n, "large_vocab", reps, gate_mps=None)
    rare = time_workload(min(n, 2_000_000), "rare_heavy", max(reps - 1, 2), gate_mps=None)
    return {
        "tool": "infostat.benchmark",
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "cpu_model": _cpu_model(),
        "cpu_count": os_cpu_count(),
        "gate_mps": THROUGHPUT_GATE_MPS,
        "workloads": [common, large_vocab, rare],
        "all_gates_passed": common["gate_passed"],
    }


def os_cpu_count() -> int:
    import os

    return os.cpu_count() or 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="infostat update throughput benchmark")
    parser.add_argument("--n", type=int, default=2_000_000, help="updates per repetition")
    parser.add_argument("--reps", type=int, default=3, help="repetitions per workload")
    parser.add_argument("--json", type=Path, default=DEFAULT_REPORT, help="report output path")
    parser.add_argument("--check", action="store_true", help="exit nonzero if the 5M/s gate fails")
    args = parser.parse_args(argv)

    report = run_suite(n=args.n, reps=args.reps)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"infostat benchmark on {report['cpu_model']} ({report['cpu_count']} CPUs), Python {report['python']}")
    for workload in report["workloads"]:
        if workload["gate_passed"] is None:
            verdict = "INFO"
        else:
            verdict = "PASS" if workload["gate_passed"] else "FAIL"
        print(
            f"  {workload['workload']:<18} median={workload['median_mps']:>6.2f} M/s "
            f"min={workload['min_mps']:>6.2f} max={workload['max_mps']:>6.2f} "
            f"pairs={workload['distinct_pairs']} gate={verdict}"
        )
    print(f"report written to {args.json}")
    if args.check and not report["all_gates_passed"]:
        print("THROUGHPUT GATE FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
