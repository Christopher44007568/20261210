#!/usr/bin/env python3
"""End-to-end acceptance gates for the reproducible permutation tester.

Run from the repository root:

    python3 acceptance.py

The script uses only the Python standard library and writes
``artifacts/acceptance_report.json``.  It exits non-zero if any hard gate fails.
"""

from __future__ import annotations

import itertools
import json
import math
import platform
import resource
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from permutation_tester import (  # noqa: E402
    EmptyGroupError,
    merge_shards,
    permutation_test,
    quantile,
)
from permutation_tester.benchmark import quantile_benchmark  # noqa: E402
from permutation_tester.dataset import parse_groups  # noqa: E402
from permutation_tester.engine import evaluate_range, make_spec  # noqa: E402
from permutation_tester.interval import wilson_interval  # noqa: E402
from permutation_tester.reference import (  # noqa: E402
    exhaustive_two_group,
    sequential_canonical_reference,
)

ARTIFACTS = ROOT / "artifacts"
VALIDATION = ARTIFACTS / "validation"
VALIDATION.mkdir(parents=True, exist_ok=True)

REPORT: dict[str, Any] = {
    "tool": "permutation_tester.acceptance",
    "started_at_utc": datetime.now(timezone.utc).isoformat(),
    "python": sys.version.split()[0],
    "platform": platform.platform(),
    "checks": [],
}


def record(name: str, passed: bool, detail: dict[str, Any]) -> bool:
    entry = {"name": name, "passed": bool(passed), "detail": detail}
    REPORT["checks"].append(entry)
    print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    print("       " + json.dumps(detail, ensure_ascii=False, default=str)[:900])
    return passed


def run_check(name: str, fn: Callable[[], tuple[bool, dict[str, Any]]]) -> bool:
    started = time.perf_counter()
    try:
        passed, detail = fn()
    except Exception as exc:  # noqa: BLE001 - acceptance must record every failure
        passed, detail = False, {
            "exception": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
        }
    detail["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    return record(name, passed, detail)


UNBALANCED_DUPLICATES = {
    "control": [1, 1, 2, 3, 3, 5, 7, 7, 9],
    "treatment": [2, 4, 4, 6, 8, 8, 9, 12, 13, 15],
}


def check_exhaustive_and_empty_groups() -> tuple[bool, dict[str, Any]]:
    data = {"A": [1, 1, 2, 2, 3], "B": [2, 2, 3, 3, 4, 4, 5]}
    result = permutation_test(groups=data, exhaustive=True, alternative="two-sided")
    dataset = parse_groups(data)
    reference = exhaustive_two_group(dataset, "two-sided")

    a, b = dataset.sizes
    total = dataset.total_sum
    observed = dataset.observed_statistic
    expected_count = 0
    for chosen in itertools.combinations(range(dataset.n_samples), a):
        sum_a = math.fsum(dataset.values[index] for index in chosen)
        statistic = sum_a / a - (total - sum_a) / b
        if abs(statistic) >= abs(observed):
            expected_count += 1

    empty_details: list[dict[str, str]] = []
    for label, factory in (
        ("mapping", lambda: permutation_test({"A": [1, 2], "B": []}, n_permutations=10)),
        ("sequence", lambda: permutation_test([[1, 2], []], n_permutations=10)),
        (
            "long_declared",
            lambda: parse_groups(
                values=[1, 2, 3], labels=["a", "a", "b"], group_order=["a", "b", "c"]
            ),
        ),
    ):
        try:
            factory()
        except EmptyGroupError as exc:
            empty_details.append({"case": label, "error": str(exc)})
        else:
            empty_details.append({"case": label, "error": "EmptyGroupError was not raised"})

    passed = (
        result.extreme_count == expected_count == reference.count_two_sided
        and result.evaluated_permutations == math.comb(dataset.n_samples, a) == reference.evaluated
        and abs(result.p_value - expected_count / result.evaluated_permutations) < 1e-15
        and len(empty_details) == 3
        and all("is empty" in item["error"] for item in empty_details)
    )
    return passed, {
        "group_sizes": list(dataset.sizes),
        "distinct_values": sorted(set(dataset.values)),
        "assignments": result.evaluated_permutations,
        "extreme_count": result.extreme_count,
        "independent_count": expected_count,
        "p_exact": result.p_value,
        "empty_group_cases": empty_details,
    }


def check_tail_and_interval() -> tuple[bool, dict[str, Any]]:
    data = {"high": [10, 11, 12, 13, 14, 15], "low": [0, 1, 2, 3, 4, 5]}
    results = {
        alternative: permutation_test(
            groups=data,
            alternative=alternative,
            n_permutations=1200,
            seed=11,
            ci_method="wilson",
            keep_distribution=True,
        )
        for alternative in ("greater", "less", "two-sided")
    }
    greater, less, two = (results[name] for name in ("greater", "less", "two-sided"))

    expected_ci = wilson_interval(two.extreme_count, two.evaluated_permutations, 0.95)
    ci_ok = (
        two.p_confidence_interval is not None
        and two.p_confidence_interval.method == "wilson_score"
        and two.p_confidence_interval.approximate is True
        and abs(two.p_confidence_interval.lower - expected_ci.lower) < 1e-15
        and abs(two.p_confidence_interval.upper - expected_ci.upper) < 1e-15
        and 0.0 <= two.p_confidence_interval.lower <= two.p_confidence_interval.upper <= 1.0
    )
    # Recompute the canonical distribution and compare the retained q95 directly.
    dataset = parse_groups(data)
    reference = sequential_canonical_reference(dataset, 1200, 11, "two-sided", True)
    reference_q95 = quantile(reference.distribution, 0.95)
    quantile_ok = abs(two.null_quantiles["quantile_0.95"] - reference_q95) < 1e-12

    passed = (
        greater.statistic > 0
        and greater.tail == "upper"
        and greater.p_value < 0.01
        and less.tail == "lower"
        and less.p_value > 0.9
        and two.tail == "both"
        and two.p_value < 0.01
        and ci_ok
        and quantile_ok
        and json.dumps(two.to_dict(), allow_nan=False).strip()
    )
    return passed, {
        "observed_statistic": greater.statistic,
        "p": {name: result.p_value for name, result in results.items()},
        "counts": {name: result.extreme_count for name, result in results.items()},
        "ci_two_sided": two.p_confidence_interval.to_dict() if two.p_confidence_interval else None,
        "q95_result": two.null_quantiles["quantile_0.95"],
        "q95_reference": reference_q95,
        "ci_declared_approximate": True,
    }

def check_worker_and_repeat_invariance() -> tuple[bool, dict[str, Any]]:
    common = dict(
        groups=UNBALANCED_DUPLICATES,
        alternative="two-sided",
        n_permutations=1024,
        seed=20261210,
        shard_count=8,
        keep_distribution=True,
    )
    runs = {workers: permutation_test(workers=workers, **common) for workers in (1, 2, 4)}
    repeats = [permutation_test(workers=1, **common) for _ in range(2)]
    fingerprints = {result.fingerprint() for result in runs.values()}
    fingerprints.update(result.fingerprint() for result in repeats)
    core_equal = all(result.canonical_core() == runs[1].canonical_core() for result in runs.values())

    csv_path = VALIDATION / "invariance-sample.csv"
    csv_path.write_text(
        "value,group\n"
        + "".join(f"{value},{label}\n" for label, values in UNBALANCED_DUPLICATES.items() for value in values),
        encoding="utf-8",
    )
    cli_fingerprints: list[str] = []
    cli_outputs: list[dict[str, Any]] = []
    for workers in (1, 4):
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "permutation_tester",
                "run",
                "--csv",
                str(csv_path),
                "--seed",
                "20261210",
                "-B",
                "512",
                "--alternative",
                "two-sided",
                "--workers",
                str(workers),
                "--shard-count",
                "6",
                "--ci-method",
                "wilson",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            timeout=120,
        )
        if completed.returncode != 0:
            return False, {"cli_error": completed.stderr[-2000:]}
        payload = json.loads(completed.stdout)
        cli_fingerprints.append(payload["fingerprint"])
        cli_outputs.append(payload)

    passed = (
        len(fingerprints) == 1
        and core_equal
        and cli_fingerprints[0] == cli_fingerprints[1]
        and cli_outputs[0]["p_value"] == cli_outputs[1]["p_value"]
    )
    return passed, {
        "in_process_fingerprint": next(iter(fingerprints)),
        "worker_p_values": {str(workers): result.p_value for workers, result in runs.items()},
        "worker_counts": {str(workers): result.extreme_count for workers, result in runs.items()},
        "cli_fingerprints": cli_fingerprints,
        "cli_p_values": [item["p_value"] for item in cli_outputs],
        "repeat_runs": 2,
    }


def check_shard_merge_reference() -> tuple[bool, dict[str, Any]]:
    baseline = permutation_test(
        groups=UNBALANCED_DUPLICATES,
        alternative="two-sided",
        n_permutations=800,
        seed=77158,
        shard_count=1,
        workers=1,
    )
    shard_fingerprints: dict[str, str] = {}
    for shard_count in (2, 3, 5, 8, 13):
        result = permutation_test(
            groups=UNBALANCED_DUPLICATES,
            alternative="two-sided",
            n_permutations=800,
            seed=77158,
            shard_count=shard_count,
            workers=1,
        )
        shard_fingerprints[str(shard_count)] = result.fingerprint()
    sized = permutation_test(
        groups=UNBALANCED_DUPLICATES,
        alternative="two-sided",
        n_permutations=800,
        seed=77158,
        shard_size=97,
        workers=1,
    )

    dataset = parse_groups(UNBALANCED_DUPLICATES)
    reference = sequential_canonical_reference(dataset, 800, 77158, "two-sided")
    spec = make_spec(dataset, 77158, "two-sided", keep_distribution=False)
    raw_shards = [
        evaluate_range(spec, shard_id, start, end)
        for shard_id, (start, end) in enumerate([(0, 120), (120, 260), (260, 400), (400, 400), (400, 610), (610, 800)])
    ]
    merge_permutations_equal = True
    checked_permutations = 0
    for order in itertools.permutations(raw_shards):
        merged = merge_shards(list(order))
        checked_permutations += 1
        if (
            merged.evaluated != reference.evaluated
            or merged.count_two_sided != reference.count_two_sided
            or merged.count_greater != reference.count_greater
            or merged.count_less != reference.count_less
        ):
            merge_permutations_equal = False
            break

    passed = (
        all(fingerprint == baseline.fingerprint() for fingerprint in shard_fingerprints.values())
        and sized.fingerprint() == baseline.fingerprint()
        and baseline.extreme_count == reference.count_two_sided
        and merge_permutations_equal
        and checked_permutations == 720
    )
    return passed, {
        "baseline_fingerprint": baseline.fingerprint(),
        "shard_fingerprints": shard_fingerprints,
        "shard_size_fingerprint": sized.fingerprint(),
        "reference_count": reference.count_two_sided,
        "merge_permutations_checked": checked_permutations,
        "all_merge_orders_equal": merge_permutations_equal,
        "empty_shard_included": True,
    }


def check_early_stop() -> tuple[bool, dict[str, Any]]:
    config = {
        "mode": "precision",
        "min_permutations": 100,
        "target_half_width": 0.15,
        "confidence": 0.95,
    }
    common = dict(
        groups=UNBALANCED_DUPLICATES,
        alternative="two-sided",
        n_permutations=2000,
        seed=20261210,
        shard_size=100,
        early_stop=config,
    )
    sequential = permutation_test(workers=1, **common)
    parallel = permutation_test(workers=4, **common)
    dataset = parse_groups(UNBALANCED_DUPLICATES)
    reference = sequential_canonical_reference(
        dataset, sequential.evaluated_permutations, 20261210, "two-sided"
    )
    expected_p = (reference.count_two_sided + 1) / (sequential.evaluated_permutations + 1)

    passed = (
        sequential.early_stopped is True
        and sequential.stop_reason == "precision_half_width_reached"
        and sequential.evaluated_permutations < 2000
        and sequential.evaluated_permutations == 100
        and sequential.fingerprint() == parallel.fingerprint()
        and sequential.extreme_count == reference.count_two_sided
        and sequential.p_value == expected_p
        and sequential.p_confidence_interval is not None
        and sequential.p_confidence_interval.approximate is True
    )
    return passed, {
        "completed": sequential.evaluated_permutations,
        "requested": sequential.requested_permutations,
        "stop_reason": sequential.stop_reason,
        "sequential_p": sequential.p_value,
        "parallel_p": parallel.p_value,
        "fingerprint_match": sequential.fingerprint() == parallel.fingerprint(),
        "prefix_reference_count": reference.count_two_sided,
        "prefix_reference_p": expected_p,
        "interval": sequential.p_confidence_interval.to_dict() if sequential.p_confidence_interval else None,
        "note": "Stopping is at a contiguous canonical shard boundary; no individual extreme permutation is selectively skipped.",
    }


def check_quantile_performance() -> tuple[bool, dict[str, Any]]:
    known = quantile(list(range(100_000)), 0.95)
    expected = 94_999 + 0.05 * (95_000 - 94_999)
    benchmark = quantile_benchmark(n=1_000_000, repeats=3)
    quantile_correct = math.isclose(known, expected, rel_tol=1e-12, abs_tol=1e-9)
    passed = (
        quantile_correct
        and benchmark["passed"]
        and benchmark["median_ms"] < 300.0
    )
    return passed, {"known_q95_n_100k": known, "expected": expected, "benchmark": benchmark}


def check_memory_budget() -> tuple[bool, dict[str, Any]]:
    started = time.perf_counter()
    report = subprocess.run(
        [sys.executable, "-m", "permutation_tester.benchmark", "--output", str(VALIDATION / "benchmark-report.json")],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=180,
    )
    elapsed = time.perf_counter() - started
    if report.returncode != 0:
        return False, {"benchmark_returncode": report.returncode, "stderr": report.stderr[-2000:]}
    benchmark = json.loads((VALIDATION / "benchmark-report.json").read_text(encoding="utf-8"))
    budget = benchmark["memory"]["budget"]
    passed = bool(
        budget["passed_slot_budget"]
        and budget["index_buffer_slots_ratio_to_samples"] <= 1.3
        and benchmark["quantile"]["passed"]
        and benchmark["all_gates_passed"]
    )
    return passed, {"elapsed_seconds": round(elapsed, 3), "memory_budget": budget, "benchmark_gates": benchmark["all_gates_passed"]}


def check_cli_end_to_end() -> tuple[bool, dict[str, Any]]:
    csv_path = VALIDATION / "acceptance-cli.csv"
    csv_path.write_text(
        "value,group\n1,control\n2,control\n2,control\n3,control\n12,treatment\n13,treatment\n14,treatment\n15,treatment\n",
        encoding="utf-8",
    )
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "permutation_tester",
            "run",
            "--csv",
            str(csv_path),
            "--seed",
            "20261210",
            "-B",
            "256",
            "--alternative",
            "greater",
            "--workers",
            "2",
            "--output",
            str(VALIDATION / "acceptance-cli-result.json"),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )
    if run.returncode != 0:
        return False, {"stderr": run.stderr[-2000:]}
    payload = json.loads(run.stdout)
    written = json.loads((VALIDATION / "acceptance-cli-result.json").read_text(encoding="utf-8"))
    numbers = VALIDATION / "quantile-numbers.txt"
    numbers.write_text("\n".join(str(i) for i in range(10_000)), encoding="utf-8")
    quantile = subprocess.run(
        [sys.executable, "-m", "permutation_tester", "quantile", "--file", str(numbers), "-q", ".95"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    q_value = float(quantile.stdout.strip()) if quantile.returncode == 0 else None
    passed = (
        payload["evaluated_permutations"] == 256
        and payload["p_value"] == written["p_value"]
        and payload["workers"] == 2
        and quantile.returncode == 0
        and abs(q_value - 9499.05) < 1e-10
    )
    return passed, {
        "returncode": run.returncode,
        "p_value": payload["p_value"],
        "fingerprint": payload["fingerprint"],
        "cli_quantile": q_value,
        "quantile_returncode": quantile.returncode,
        "quantile_stderr": quantile.stderr[-500:],
    }


def main() -> int:
    checks = [
        ("exhaustive_duplicates_unbalanced_empty_groups", check_exhaustive_and_empty_groups),
        ("tail_position_and_declared_interval", check_tail_and_interval),
        ("worker_count_and_repeat_invariance", check_worker_and_repeat_invariance),
        ("shard_merge_and_reference_equivalence", check_shard_merge_reference),
        ("early_stop_prefix_reproducibility", check_early_stop),
        ("quantile_95_under_300ms", check_quantile_performance),
        ("memory_state_budget_and_benchmark_gates", check_memory_budget),
        ("cli_end_to_end", check_cli_end_to_end),
    ]
    results = [run_check(name, fn) for name, fn in checks]
    REPORT["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    REPORT["all_passed"] = all(results)
    report_path = ARTIFACTS / "acceptance_report.json"
    report_path.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nACCEPTANCE {'ALL GATES PASSED' if REPORT['all_passed'] else 'FAILED'}: {report_path}")
    return 0 if REPORT["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
