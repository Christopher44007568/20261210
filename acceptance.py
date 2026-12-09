#!/usr/bin/env python3
"""End-to-end acceptance harness for the Elias-Fano inverted table."""

from __future__ import annotations

import argparse
import io
import json
import platform
import random
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elias_fano import EliasFano, merge_adjacent
from elias_fano.core import UINT64_MAX
from benchmarks.benchmark import run_benchmark


def run_unit_tests() -> dict:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
    return {
        "passed": result.wasSuccessful(),
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "output_tail": stream.getvalue()[-4000:],
    }


def verify_edge_cases() -> dict:
    checks = []

    def record(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    cross_values = [0] * 20 + [(43 << 25) | 1, (43 << 25) | 2]
    scenarios = {
        "empty": [],
        "duplicates": [7] * 120 + [0, 1, 1, 2],
        "large_gaps": [0, 10**12, (1 << 40) - 1, 1 << 40, (1 << 63) - 1, 1 << 63],
        "maximum_u64_documents": [0, 1, UINT64_MAX - 1, UINT64_MAX],
        "cross_word_run": cross_values,
    }

    for name, values in scenarios.items():
        table = EliasFano.build(values, low_bits=25 if name == "cross_word_run" else None)
        expected = sorted(values)
        traversal_ok = table.to_list() == expected
        query_set = set(expected) | {0, 1, 2, 2**32, 2**63, UINT64_MAX}
        membership_ok = True
        checked = 0
        for query in query_set:
            if query > UINT64_MAX:
                continue
            checked += 1
            if table.contains(query) != (query in expected):
                membership_ok = False
                break
        record(
            f"scenario_{name}",
            traversal_ok and membership_ok,
            f"occurrences={len(values)} queries={checked}",
        )

    left = EliasFano.build([1, 1, 3, 8])
    right = EliasFano.build([1, 2, 3, 3, 9])
    merged = merge_adjacent(left, right)
    expected_merge = sorted([1, 1, 3, 8] + [1, 2, 3, 3, 9])
    record(
        "adjacent_merge_multiset_order",
        merged.to_list() == expected_merge and merged.is_sorted(),
        f"merged_count={len(merged)}",
    )

    rng = random.Random(50138)
    randomized_ok = True
    randomized_detail = ""
    for trial in range(60):
        universe = rng.choice([16, 1024, 1 << 20, 1 << 32, 1 << 64])
        values = [rng.randrange(universe) for _ in range(rng.randrange(0, 180))]
        if values and trial % 3 == 0:
            values.extend(rng.choices(values, k=rng.randrange(1, 20)))
        rng.shuffle(values)
        table = EliasFano.build(values)
        expected = sorted(values)
        if table.to_list() != expected:
            randomized_ok = False
            randomized_detail = f"traversal mismatch trial={trial}"
            break
        for query in expected[:: max(1, len(expected) // 20)]:
            if not table.contains(query):
                randomized_ok = False
                randomized_detail = f"missing member trial={trial} query={query}"
                break
        if not randomized_ok:
            break
        for query in [rng.randrange(universe) for _ in range(80)]:
            if table.contains(query) != (query in expected):
                randomized_ok = False
                randomized_detail = f"membership mismatch trial={trial} query={query}"
                break
    record("randomized_reference_access_sets", randomized_ok, randomized_detail)

    passed = all(check["passed"] for check in checks)
    return {"passed": passed, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="use a smaller performance workload")
    parser.add_argument("--skip-unit", action="store_true", help="skip in-process unittest run")
    parser.add_argument(
        "--from-benchmark",
        type=str,
        default="",
        help="load an existing benchmark JSON report instead of rerunning it",
    )
    args = parser.parse_args()

    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)

    unit_report = None if args.skip_unit else run_unit_tests()
    edge_report = verify_edge_cases()

    if args.from_benchmark:
        benchmark_report = json.loads(Path(args.from_benchmark).read_text())
    elif args.quick:
        benchmark_report = run_benchmark(size= 800_000, query_count=80_000, repeats=3)
    else:
        benchmark_report = run_benchmark(size=2_000_000, query_count=160_000, repeats=7)

    benchmark_path = artifacts / "benchmark-report.json"
    benchmark_path.write_text(json.dumps(benchmark_report, indent=2, ensure_ascii=False))

    criteria = {
        "unit_tests": True if unit_report is None else unit_report["passed"],
        "edge_and_reference_scenarios": edge_report["passed"],
        "compression_and_speed_gates": benchmark_report["passed"],
    }
    report = {
        "uid": "5-0138",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "criteria": criteria,
        "unit_tests": unit_report,
        "edge_cases": edge_report,
        "benchmark": benchmark_report,
        "passed": all(criteria.values()),
    }
    acceptance_path = artifacts / "acceptance_report.json"
    acceptance_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))

    print("Elias-Fano acceptance summary")
    if unit_report is not None:
        print(
            f"  unit tests: {'PASS' if unit_report['passed'] else 'FAIL'} "
            f"({unit_report['tests_run']} tests)"
        )
    print(f"  edge scenarios: {'PASS' if edge_report['passed'] else 'FAIL'}")
    for check in edge_report["checks"]:
        print(f"    - {check['name']}: {'PASS' if check['passed'] else 'FAIL'} {check['detail']}")
    gates = benchmark_report["gates"]
    for name, passed in gates.items():
        print(f"  benchmark gate {name}: {'PASS' if passed else 'FAIL'}")
    speedups = benchmark_report["speedups"]
    print(
        "  speedup vs Python list binary: "
        f"{speedups['ef_vs_python_list_binary_median']:.2f}x median"
    )
    print(f"  report: {acceptance_path}")
    print("ACCEPTANCE:", "PASS" if report["passed"] else "FAIL")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
