#!/usr/bin/env python3
"""End-to-end acceptance harness for the ``infostat`` delivery brief.

Run from the repository root::

    python3 acceptance.py

Every hard requirement from the task statement is checked with deterministic
data and the structured result is written to
``artifacts/acceptance_report.json``.  The process exits non-zero if any check
fails.  This script uses only the Python standard library.
"""

from __future__ import annotations

import itertools
import json
import math
import platform
import random
import resource
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from infostat import InformationStats, merge_shards  # noqa: E402
from infostat.benchmark import run_suite  # noqa: E402
from infostat.reference import max_abs_error  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)
TOLERANCE = 1e-10

REPORT: dict = {
    "tool": "infostat.acceptance",
    "started_at_utc": datetime.now(timezone.utc).isoformat(),
    "python": sys.version.split()[0],
    "platform": platform.platform(),
    "tolerance": TOLERANCE,
    "checks": [],
}


def record(name: str, passed: bool, detail: dict) -> bool:
    entry = {"name": name, "passed": bool(passed), "detail": detail}
    REPORT["checks"].append(entry)
    status = "PASS" if passed else "FAIL"
    print(f"[{status}] {name}")
    print("       " + json.dumps(detail, ensure_ascii=False, default=str)[:600])
    return passed


def run_check(name: str, fn) -> bool:
    started = time.perf_counter()
    try:
        passed, detail = fn()
    except Exception as exc:  # noqa: BLE001 - harness must report every failure
        passed, detail = False, {
            "exception": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=6),
        }
    detail["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    return record(name, passed, detail)


def _stats_from_map(joint_map: dict, **kwargs) -> InformationStats:
    stats = InformationStats(**kwargs)
    for (x, y), count in joint_map.items():
        stats.update(x, y, count)
    return stats


def check_accuracy() -> tuple[bool, dict]:
    datasets: dict[str, InformationStats] = {}

    uniform = {}
    for x in range(8):
        for y in range(9):
            uniform[(x, y)] = 100
    datasets["uniform_8x9"] = _stats_from_map(uniform)

    rng = random.Random(20261210)
    random_map: dict = {}
    for _ in range(600):
        key = (rng.randrange(30), rng.randrange(40))
        random_map[key] = random_map.get(key, 0) + rng.randrange(1, 60)
    datasets["seeded_random"] = _stats_from_map(random_map)

    tail = {(i, (i * 7 + 3) % 4000): 1 for i in range(4000)}
    datasets["rare_singletons_4000"] = _stats_from_map(tail)

    datasets["constant_huge"] = _stats_from_map({("only", "only"): 10**100})

    deterministic = {(i, (i * 3) % 200): 3 for i in range(200)}
    datasets["deterministic_permutation"] = _stats_from_map(deterministic)

    worst_overall = 0.0
    per_dataset = {}
    for name, stats in datasets.items():
        errors = max_abs_error(stats.snapshot())
        worst = max(errors.values())
        worst_overall = max(worst_overall, worst)
        per_dataset[name] = {metric: f"{error:.3e}" for metric, error in errors.items()}

    report = datasets["uniform_8x9"].report()
    known_checks = {
        "uniform_joint_H_matches_ln72": abs(report.entropy_joint - math.log(72)) < 1e-12,
        "uniform_MI_is_zero": abs(report.mutual_information) < 1e-12,
        "deterministic_MI_matches_ln200": abs(
            datasets["deterministic_permutation"].report().mutual_information - math.log(200)
        )
        < 1e-12,
        "constant_all_zero": all(
            getattr(datasets["constant_huge"].report(), field) == 0.0
            for field in (
                "entropy_x",
                "entropy_y",
                "entropy_joint",
                "mutual_information",
                "conditional_entropy_x_given_y",
                "conditional_entropy_y_given_x",
            )
        ),
    }
    passed = worst_overall <= TOLERANCE and all(known_checks.values())
    return passed, {
        "tolerance": TOLERANCE,
        "worst_abs_error_vs_decimal70": f"{worst_overall:.3e}",
        "per_dataset": per_dataset,
        "known_value_checks": known_checks,
    }


def check_merge_order() -> tuple[bool, dict]:
    rng = random.Random(77)
    shards = []
    expected: dict = {}
    for shard_id in range(6):
        shard = InformationStats(name=f"shard-{shard_id}")
        for _ in range(400):
            x, y, weight = rng.randrange(20), rng.randrange(30), rng.randrange(1, 5)
            shard.update(x, y, weight)
        shards.append(shard)
        for key, count in shard.joint_counts.items():
            expected[key] = expected.get(key, 0) + count

    reference = merge_shards(shards).report().as_dict()
    permutation_count = 0
    mismatches = []
    for permutation in itertools.permutations(shards):
        permutation_count += 1
        merged = merge_shards(permutation)
        if dict(merged.joint_counts) != expected:
            mismatches.append("counts")
            break
        if merged.report().as_dict() != reference:
            mismatches.append("report")
            break

    # Different merge tree shape (pairwise addition) must agree too.
    tree = shards[0]
    for shard in shards[1:]:
        tree = tree + shard
    tree_ok = tree.report().as_dict() == reference

    passed = not mismatches and tree_ok
    return passed, {
        "shards": len(shards),
        "permutations_checked": permutation_count,
        "all_count_maps_equal": not any(m == "counts" for m in mismatches),
        "all_reports_bitwise_equal": not mismatches,
        "tree_merge_equal": tree_ok,
        "distinct_pairs": len(expected),
    }


def check_snapshot_immutability() -> tuple[bool, dict]:
    stats = InformationStats()
    stats.update("a", "x")
    published = stats.snapshot()
    before = published.report().as_dict()
    before_json = published.report().to_json()

    stats.update("a", "x", 50)
    stats.update("new-category", "new-y")
    stats.update("another", "pair")

    after = published.report().as_dict()
    proxy_blocked = False
    try:
        published.joint[("hack", "hack")] = 1
    except TypeError:
        proxy_blocked = True

    later_snapshot = stats.snapshot()
    passed = (
        before == after
        and published.report().to_json() == before_json
        and proxy_blocked
        and published.report().distinct_pairs == 1
        and later_snapshot.report().distinct_pairs == 3
        and stats.category_count() == 3
    )
    return passed, {
        "published_pairs_before": before["categories"]["distinct_pairs"],
        "published_pairs_after_live_updates": after["categories"]["distinct_pairs"],
        "later_snapshot_pairs": later_snapshot.report().distinct_pairs,
        "mapping_proxy_read_only": proxy_blocked,
        "report_json_stable": published.report().to_json() == before_json,
    }


def check_edge_cases() -> tuple[bool, dict]:
    findings = {}
    all_ok = True

    # Constant joint distributions at extreme weights must never yield NaN/Inf.
    constant_rows = []
    for weight in (1, 2, 10**6, 10**12, 10**100):
        stats = InformationStats()
        stats.update("same", "same", weight)
        report = stats.report()
        values = [
            report.entropy_x,
            report.entropy_y,
            report.entropy_joint,
            report.mutual_information,
            report.conditional_entropy_x_given_y,
            report.conditional_entropy_y_given_x,
        ]
        finite = all(math.isfinite(value) for value in values)
        zero = all(value == 0.0 for value in values)
        json_safe = "NaN" not in report.to_json() and "Infinity" not in report.to_json()
        constant_rows.append({"weight": weight, "finite": finite, "all_zero": zero, "json_safe": json_safe})
        all_ok &= finite and zero and json_safe
    findings["constant_joint"] = constant_rows

    # Empty state.
    empty = InformationStats().report()
    empty_ok = (
        empty.total == 0
        and empty.entropy_joint == 0.0
        and empty.mutual_information == 0.0
        and json.loads(empty.to_json())["total"] == 0
    )
    findings["empty_state_zero"] = empty_ok
    all_ok &= empty_ok

    # Missing items: exclude vs category policies.
    excluded = InformationStats()
    excluded.update("a", "x")
    excluded.update(None, "y")
    excluded.update("b", None)
    excluded.update(float("nan"), "z")
    excluded.update(None, None)
    er = excluded.report()
    exclude_ok = (
        er.total == 1
        and er.missing_total == 4
        and er.missing_x == 3
        and er.missing_y == 2
        and er.missing_both == 1
        and er.distinct_pairs == 1
    )
    findings["missing_exclude"] = {
        "ok": exclude_ok,
        "total": er.total,
        "missing": [er.missing_total, er.missing_x, er.missing_y, er.missing_both],
    }
    all_ok &= exclude_ok

    categorized = InformationStats(missing_policy="category")
    categorized.update("a", "x")
    categorized.update(None, "y")
    categorized.update("b", None)
    categorized.update(None, None)
    cr = categorized.report()
    category_ok = cr.total == 4 and cr.distinct_pairs == 4 and math.isfinite(cr.entropy_joint)
    findings["missing_category"] = {"ok": category_ok, "pairs": cr.distinct_pairs}
    all_ok &= category_ok

    # Conditional terms: every per-condition row finite and within entropy bound.
    rng = random.Random(31337)
    stats = InformationStats()
    for _ in range(5000):
        stats.update(rng.randrange(8), rng.randrange(13), rng.randrange(1, 6))
    snapshot = stats.snapshot()
    rows_ok = True
    row_count = 0
    for given in ("x", "y"):
        for row in snapshot.conditional_breakdown(given):
            row_count += 1
            entropy_value = float(row["conditional_entropy"])
            bound = math.log(int(row["distinct_values"]))
            if not (math.isfinite(entropy_value) and -1e-12 <= entropy_value <= bound + 1e-12):
                rows_ok = False
    summed_y = math.fsum(float(r["contribution"]) for r in snapshot.conditional_breakdown("y"))
    terms_match = abs(summed_y - snapshot.report().conditional_entropy_x_given_y) < 1e-12
    findings["conditional_terms"] = {
        "rows": row_count,
        "all_finite_and_bounded": rows_ok,
        "contributions_sum_to_conditional": terms_match,
    }
    all_ok &= rows_ok and terms_match

    return all_ok, findings


def check_shard_equivalence() -> tuple[bool, dict]:
    rng = random.Random(909)
    records = [(rng.randrange(50), rng.randrange(60), rng.randrange(1, 10)) for _ in range(20000)]
    shards = [InformationStats() for _ in range(4)]
    for index, (x, y, weight) in enumerate(records):
        shards[index % 4].update(x, y, weight)
    merged = merge_shards(shards)
    single = InformationStats()
    for x, y, weight in records:
        single.update(x, y, weight)
    merged_report = merged.report()
    single_report = single.report()
    scalar_fields = [
        "entropy_x",
        "entropy_y",
        "entropy_joint",
        "mutual_information",
        "conditional_entropy_x_given_y",
        "conditional_entropy_y_given_x",
    ]
    max_diff = max(
        abs(getattr(merged_report, field) - getattr(single_report, field)) for field in scalar_fields
    )
    counts_equal = dict(merged.joint_counts) == dict(single.joint_counts)
    passed = counts_equal and max_diff < 1e-12 and merged.total == single.total == sum(w for *_ , w in records)
    return passed, {
        "records": len(records),
        "shards": 4,
        "counts_equal": counts_equal,
        "max_scalar_difference": f"{max_diff:.3e}",
        "total": merged.total,
    }


def check_throughput() -> tuple[bool, dict]:
    suite = run_suite(n=2_000_000, reps=3)
    common = suite["workloads"][0]
    passed = bool(common["gate_passed"])
    return passed, {
        "gate_mps": suite["gate_mps"],
        "machine": f"{suite['cpu_model']} ({suite['cpu_count']} CPUs)",
        "python": suite["python"],
        "workloads": suite["workloads"],
        "gate_passed": passed,
    }


def check_storage_growth() -> tuple[bool, dict]:
    category_count = 150_000
    stats = InformationStats()
    for index in range(category_count):
        stats.update(index, index)
    marginal_x, marginal_y = stats.marginal_counts()
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    bytes_estimate = stats.state_bytes_estimate()
    passed = (
        stats.category_count() == category_count
        and len(stats.joint_counts) == category_count
        and len(marginal_x) == category_count
        and len(marginal_y) == category_count
        and stats.total == category_count
    )
    return passed, {
        "distinct_pairs_stored": stats.category_count(),
        "distinct_x": len(marginal_x),
        "distinct_y": len(marginal_y),
        "store_bytes_estimate": bytes_estimate,
        "bytes_per_pair_estimate": round(bytes_estimate / category_count, 1),
        "process_max_rss_kb": rss_kb,
        "note": "No vocabulary array is allocated; the only stored structure is the sparse joint dict.",
    }


def check_cli() -> tuple[bool, dict]:
    payload = (
        '{"x":"a","y":"x"}\n'
        '{"x":"a","y":"x"}\n'
        '{"x":"b","y":"y","count":2}\n'
        '[ "c", "z", 3 ]\n'
    )
    result = subprocess.run(
        [sys.executable, "-m", "infostat.cli"],
        input=payload,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    if result.returncode != 0:
        return False, {"returncode": result.returncode, "stderr": result.stderr[-800:]}
    report = json.loads(result.stdout)
    expected_joint = -(
        2 * (2 / 7) * math.log(2 / 7) + (3 / 7) * math.log(3 / 7)
    )
    ok = (
        report["total"] == 7
        and report["categories"]["distinct_pairs"] == 3
        and abs(report["entropy_joint"] - expected_joint) < 1e-12
    )
    return ok, {"returncode": 0, "report": report}


def main() -> int:
    checks = [
        ("accuracy_vs_high_precision_1e-10", check_accuracy),
        ("merge_order_independence_720_permutations", check_merge_order),
        ("published_snapshot_immutability", check_snapshot_immutability),
        ("zero_rare_missing_constant_overflow_guards", check_edge_cases),
        ("multi_shard_equivalence_to_single_stream", check_shard_equivalence),
        ("storage_grows_only_with_real_categories", check_storage_growth),
        ("cli_report_generation", check_cli),
        ("update_throughput_5m_per_second", check_throughput),
    ]
    all_passed = True
    for name, fn in checks:
        if not run_check(name, fn):
            all_passed = False

    REPORT["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    REPORT["all_passed"] = all_passed
    output_path = ARTIFACTS / "acceptance_report.json"
    output_path.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"\nAcceptance report written to {output_path}")
    print("ALL ACCEPTANCE CHECKS PASSED" if all_passed else "SOME ACCEPTANCE CHECKS FAILED")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
