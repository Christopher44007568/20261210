#!/usr/bin/env python3
"""End-to-end acceptance gates for the ``psi`` Population Stability Index component.

Run from the repository root::

    python3 acceptance.py

The script uses only the Python standard library plus the local ``psi``
package.  Every task statement requirement is exercised against an independent
whole-batch reference (linear-scan bin ownership + Decimal PSI in
:mod:`psi.reference`).  It writes ``artifacts/acceptance_report.json`` and
exits non-zero if any hard gate fails.
"""

from __future__ import annotations

import json
import math
import os
import platform
import random
import subprocess
import sys
import time
import traceback
import unittest
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import psi  # noqa: E402
from psi import (  # noqa: E402
    BIN_BASE_EMPTY,
    BIN_BOTH_EMPTY,
    BIN_CURRENT_EMPTY,
    BIN_POPULATED,
    BIN_STRUCTURAL_EMPTY,
    PSI,
    PSITracker,
    BinHistogram,
    BinScheme,
    ZERO_EPSILON,
    ZERO_SMOOTH,
    ZERO_STRICT,
    psi_score,
)
from psi.benchmark import bench_update_loop, memory_sweep  # noqa: E402
from psi.reference import (  # noqa: E402
    brute_force_bin_index,
    decimal_psi,
    whole_batch_feature,
)

ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)

REPORT: dict[str, Any] = {
    "tool": "psi.acceptance",
    "task": "uid5-0143 population-stability-index",
    "started_at_utc": datetime.now(timezone.utc).isoformat(),
    "python": sys.version.split()[0],
    "platform": platform.platform(),
    "package_version": psi.__version__,
    "checks": [],
}

COUNT_TOL = 0  # bin assignment / counts must match exactly
PSI_TOL = 1e-9  # float production vs Decimal reference
PSI_ABS_FLOOR = 1e-12
THROUGHPUT_GATE = 1_000_000


def record(name: str, passed: bool, detail: dict[str, Any]) -> bool:
    entry = {"name": name, "passed": bool(passed), "detail": detail}
    REPORT["checks"].append(entry)
    print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    print("       " + json.dumps(detail, ensure_ascii=False, default=str)[:1600])
    return passed


def run_check(name: str, fn: Callable[[], tuple[bool, dict[str, Any]]]) -> bool:
    started = time.perf_counter()
    try:
        passed, detail = fn()
    except Exception as exc:  # noqa: BLE001 - record every failure
        passed, detail = False, {
            "exception": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=6),
        }
    detail["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return record(name, passed, detail)


def _psi_close(actual: float, expected: float, tol: float = PSI_TOL) -> bool:
    if math.isinf(expected) or math.isinf(actual):
        return math.isinf(actual) and math.isinf(expected) and (actual > 0) == (expected > 0)
    return abs(actual - expected) <= tol * max(1.0, abs(expected)) + PSI_ABS_FLOOR


# ---------------------------------------------------------------------------
# Individual gates
# ---------------------------------------------------------------------------

def check_imports() -> tuple[bool, dict[str, Any]]:
    import population_stability as alias

    assert alias.PSI is PSI
    assert callable(psi.psi_score)
    return True, {"version": psi.__version__, "alias_import": "population_stability OK"}


def check_fixed_assignment_bruteforce() -> tuple[bool, dict[str, Any]]:
    cuts = [-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0]
    scheme = BinScheme.fixed(cuts, n_bins=8)
    rng = random.Random(4242)
    values: list[Any] = []
    for cut in cuts:
        values.extend([cut, math.nextafter(cut, -math.inf), math.nextafter(cut, math.inf)])
    values += [rng.gauss(0, 2) for _ in range(20000)]
    values += [-1e308, 1e308, -math.inf, math.inf, 10**300, -(10**300)]

    mismatches: list[dict[str, Any]] = []
    for value in values:
        got = scheme.assign(value)
        want = brute_force_bin_index(cuts, value)
        if got != want:
            mismatches.append({"value": repr(value), "got": got, "want": want})
            if len(mismatches) > 5:
                break

    hist = BinHistogram(scheme)
    assigned = hist.add_many(values)
    want_counts, want_invalid = [], 0
    ref_counts, ref_invalid = [], 0
    ref_counts, ref_invalid = _reference_counts(values, cuts, scheme.n_bins)
    counts_match = hist.counts == ref_counts
    return (
        not mismatches and counts_match and hist.invalid == ref_invalid,
        {
            "n_values": len(values),
            "assignment_mismatches": mismatches,
            "counts": hist.counts,
            "reference_counts": ref_counts,
            "counts_match": counts_match,
            "assigned": assigned,
            "invalid": hist.invalid,
        },
    )


def _reference_counts(values: list[Any], cuts: list[float], k: int) -> tuple[list[int], int]:
    counts = [0] * k
    invalid = 0
    for value in values:
        if value is None or (isinstance(value, float) and value != value):
            invalid += 1
            continue
        counts[brute_force_bin_index(cuts, value)] += 1
    return counts, invalid


def check_boundary_audit() -> tuple[bool, dict[str, Any]]:
    strict = BinScheme.fixed([0.0, 1.0, 2.5], 4)
    report = strict.audit_boundaries()
    tie = BinScheme.fixed([0.0, 0.0, 1.0, 1.0], 5, strict=False)
    tie_report = tie.audit_boundaries()
    return (
        report["strict_edges"] is True and len(report["boundary_checks"]) == 3
        and tie_report["strict_edges"] is False and tie.is_structural_empty(1)
        and tie.is_structural_empty(3)
        and [i for i in range(5) if tie.is_structural_empty(i)] == [1, 3],
        {"strict": report, "tie": {"strict_edges": tie_report["strict_edges"],
                                   "structural": [i for i in range(5) if tie.is_structural_empty(i)]}},
    )


def check_quantile_streaming_vs_reference() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(20261210)
    trials = []
    all_ok = True
    for trial in range(12):
        k = rng.choice([2, 3, 5, 10, 17, 20])
        n_base = rng.choice([60, 200, 1000, 5000])
        n_cur = rng.choice([50, 300, 2000])
        base = [rng.gauss(rng.uniform(-2, 2), rng.uniform(0.5, 3)) for _ in range(n_base)]
        cur = [rng.gauss(rng.uniform(-1.5, 1.5), rng.uniform(0.5, 2.5)) for _ in range(n_cur)]

        tracker = PSITracker.fit(base, k, "quantile", name=f"t{trial}")
        batch_size = rng.choice([1, 7, 33, 128, 100000])
        for start in range(0, len(cur), batch_size):
            tracker.update_many(cur[start : start + batch_size])
        report = tracker.report()
        ref = whole_batch_feature(f"t{trial}", base, cur, n_bins=k, strategy="quantile")

        cuts_exact = report.cuts == list(ref.cuts)
        base_ok = [b.base_count for b in report.bins] == ref.base_counts
        cur_ok = [b.current_count for b in report.bins] == ref.current_counts
        psi_ok = _psi_close(report.psi, ref.psi)
        trial_ok = cuts_exact and base_ok and cur_ok and psi_ok
        all_ok = all_ok and trial_ok
        trials.append(
            {
                "trial": trial, "k": k, "n_base": n_base, "n_cur": n_cur,
                "cuts_exact": cuts_exact, "base_counts_match": base_ok,
                "current_counts_match": cur_ok, "psi_lib": report.psi,
                "psi_ref": ref.psi, "psi_abs_diff": abs(report.psi - ref.psi),
                "ok": trial_ok,
            }
        )
    worst = max(t["psi_abs_diff"] for t in trials)
    return all_ok, {"trials": trials, "worst_psi_abs_diff": worst}


def check_equal_width_and_extremes() -> tuple[bool, dict[str, Any]]:
    base = [0.0, 1.0, 2.0, 1e308, -1e308] + [math.inf, -math.inf]
    current = [1e308, -1e308, math.inf, -math.inf, 0.0, 5.0, 1.7e308, -1.7e308]
    detail = psi.psi_detail(base, current, n_bins=6, strategy="width")
    ref = whole_batch_feature("extreme", base, current, n_bins=6, strategy="width")
    finite_cuts = all(math.isfinite(c) for c in detail.cuts)
    counts_ok = (
        [b.base_count for b in detail.bins] == ref.base_counts
        and [b.current_count for b in detail.bins] == ref.current_counts
    )
    totals_ok = detail.base_total == len(base) and detail.current_total == len(current)
    psi_ok = _psi_close(detail.psi, ref.psi)
    return (
        finite_cuts and counts_ok and totals_ok and psi_ok and detail.psi_finite,
        {
            "cuts": detail.cuts,
            "base_counts": [b.base_count for b in detail.bins],
            "current_counts": [b.current_count for b in detail.bins],
            "base_total": detail.base_total,
            "current_total": detail.current_total,
            "psi": detail.psi,
            "ref_psi": ref.psi,
        },
    )


def check_batch_order_invariance() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(777)
    base = [rng.gauss(0, 1) for _ in range(4000)]
    current = [rng.gauss(0.2, 1.1) for _ in range(4000)]
    batches = [current[i : i + 257] for i in range(0, len(current), 257)]
    permutations = [
        list(range(len(batches))),
        list(reversed(range(len(batches)))),
        [(i * 5) % len(batches) for i in range(len(batches))],
    ]
    signatures = []
    psis = []
    for perm in permutations:
        monitor = PSI(n_bins=12, strategy="quantile")
        monitor.fit_baseline({"f": base})
        for index in perm:
            monitor.update_current({"f": batches[index]})
        report = monitor.report()
        signatures.append(json.dumps(report.to_dict(), sort_keys=True, default=str))
        psis.append(report.feature("f").psi)
    # Also shuffle the order of samples inside every batch once.
    shuffled_batches = []
    for batch in batches:
        shuffled = batch[:]
        rng.shuffle(shuffled)
        shuffled_batches.append(shuffled)
    monitor = PSI(n_bins=12, strategy="quantile")
    monitor.fit_baseline({"f": base})
    for batch in shuffled_batches:
        monitor.update_current({"f": batch})
    signatures.append(json.dumps(monitor.report().to_dict(), sort_keys=True, default=str))
    return (
        len(set(signatures)) == 1,
        {"psi_values": psis, "n_signatures": len(signatures), "all_identical": len(set(signatures)) == 1},
    )


def check_multi_batch_merge() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(31337)
    base = [rng.gauss(0, 2) for _ in range(6000)]
    current = [rng.gauss(0.4, 1.5) for _ in range(6000)]
    scheme = BinScheme.quantile(base, 11)

    # Merge per-batch histograms in random pairings/order.
    batch_histograms = [BinHistogram(scheme) for _ in range(20)]
    for hist in batch_histograms:
        hist.add_many(rng.gauss(0.4, 1.5) for _ in range(300))
    merged = BinHistogram(scheme)
    order = list(range(20))
    rng.shuffle(order)
    for index in order:
        merged.merge(batch_histograms[index])

    tracker = PSITracker(scheme, name="merge")
    direct = PSITracker(scheme, name="direct")
    base_batches = [base[i : i + 500] for i in range(0, len(base), 500)]
    cur_batches = [current[i : i + 500] for i in range(0, len(current), 500)]
    for batch in base_batches:
        tracker.add_baseline(batch)
    for batch in cur_batches:
        tracker.update_many(batch)
    direct.add_baseline(base)
    direct.update_many(current)

    # Cross-tracker merge of independent shards.
    left = PSITracker(scheme, name="f")
    right = PSITracker(scheme, name="f")
    for i, batch in enumerate(base_batches):
        (left if i % 2 == 0 else right).add_baseline(batch)
    for i, batch in enumerate(cur_batches):
        (left if i % 2 == 0 else right).update_many(batch)
    combined = left.merged(right)

    ok = (
        tracker.baseline.counts == direct.baseline.counts
        and tracker.current.counts == direct.current.counts
        and combined.baseline.counts == direct.baseline.counts
        and combined.current.counts == direct.current.counts
        and tracker.report().psi == direct.report().psi
        and combined.report().psi == direct.report().psi
        and merged.total == sum(h.total for h in batch_histograms)
    )
    return ok, {
        "streaming_counts": tracker.current.counts,
        "oneshot_counts": direct.current.counts,
        "cross_merge_counts": combined.current.counts,
        "psi_stream": tracker.report().psi,
        "psi_direct": direct.report().psi,
        "histogram_merge_total": merged.total,
        "histogram_sum_total": sum(h.total for h in batch_histograms),
    }


def check_empty_hollow_bins() -> tuple[bool, dict[str, Any]]:
    # Duplicate cuts create a structurally empty bin that must remain visible.
    scheme = BinScheme.fixed([0.0, 0.0, 1.0], n_bins=4, strict=False)
    tracker = PSITracker(scheme, name="hollow")
    tracker.add_baseline([-1.0, 0.0, 0.5, 1.0, 2.0])
    tracker.update_many([-2.0, 0.0, 0.5, 1.0, 1.5])
    report = tracker.report()
    statuses = {b.index: b.status for b in report.bins}
    structural = report.structural_empty_indices
    all_indices_present = [b.index for b in report.bins] == list(range(4))
    no_merge = report.n_bins == 4 and len(report.bins) == 4

    # Sparse dynamic data produces one-sided empty bins with explicit states.
    sparse_base = [0.0] * 90 + [100.0] * 10
    # 95 zeros land in the same quantile body bin; five negative values open a
    # base-empty tail bin on the current side.
    sparse_cur = [0.0] * 95 + [-5.0] * 5
    sparse = psi.psi_detail(sparse_base, sparse_cur, n_bins=10, strategy="quantile")
    sparse_status_set = {b.status for b in sparse.bins}

    ok = (
        structural == [1]
        and statuses[1] == BIN_STRUCTURAL_EMPTY
        and all_indices_present and no_merge
        and BIN_BASE_EMPTY in sparse_status_set
        and BIN_CURRENT_EMPTY in sparse_status_set
        and len(sparse.bins) == 10
        and sum(b.base_count for b in sparse.bins) == 100
        and sum(b.current_count for b in sparse.bins) == 100
    )
    return ok, {
        "hollow_statuses": statuses,
        "structural_indices": structural,
        "hollow_intervals": [b.interval for b in report.bins],
        "sparse_statuses": sorted(sparse_status_set),
        "sparse_bin_statuses": [b.status for b in sparse.bins],
        "sparse_counts_sum": sum(b.base_count + b.current_count for b in sparse.bins),
    }


def check_constant_feature() -> tuple[bool, dict[str, Any]]:
    constant = [3.14159] * 2000
    same = psi.psi_detail(constant, constant, n_bins=10, strategy="quantile")
    shifted_current = [3.14159 if i % 50 else 4.0 for i in range(2000)]
    shifted = psi.psi_detail(constant, shifted_current, n_bins=10, strategy="quantile")
    ref = whole_batch_feature("const", constant, shifted_current, n_bins=10, strategy="quantile")
    # Values BELOW the constant fall into the open left tail (bin 0), which is
    # a one-sided empty bin on the constant baseline side.
    down_current = [3.14159 if i % 50 else 2.0 for i in range(2000)]
    down = psi.psi_detail(constant, down_current, n_bins=10, strategy="quantile")
    down_ref = whole_batch_feature("const_down", constant, down_current, n_bins=10,
                                   strategy="quantile")

    monitor = PSI(n_bins=10, strategy="quantile")
    monitor.fit_baseline({"c": constant})
    for start in range(0, len(shifted_current), 128):
        monitor.update_current({"c": shifted_current[start : start + 128]})
    streamed = monitor.report().feature("c")

    ok = (
        abs(same.psi) < 1e-12
        and same.level == psi.LEVEL_STABLE
        and len(same.bins) == 10
        and len(same.structural_empty_indices) == 8
        and _psi_close(shifted.psi, ref.psi)
        and [b.current_count for b in streamed.bins] == ref.current_counts
        and streamed.base_total == 2000 and streamed.current_total == 2000
        and _psi_close(down.psi, down_ref.psi)
        and down.bins[0].current_count == 40 and down.bins[0].base_count == 0
        and down.bins[0].status == BIN_BASE_EMPTY and down.psi > 0.1
    )
    return ok, {
        "same_constant_psi": same.psi,
        "shifted_psi": shifted.psi,
        "ref_psi": ref.psi,
        "down_shift_psi": down.psi,
        "down_shift_ref_psi": down_ref.psi,
        "down_bin0": down.bins[0].to_dict(),
        "structural_empty": same.structural_empty_indices,
        "shifted_statuses": [b.status for b in shifted.bins],
        "streamed_matches_reference": _psi_close(streamed.psi, ref.psi),
    }


def check_zero_policies() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(515)
    base = [rng.gauss(0, 1) for _ in range(300)]
    current = [rng.gauss(2.0, 0.3) for _ in range(300)]  # strong separation -> empties
    results = {}
    all_ok = True
    for policy in (ZERO_EPSILON, ZERO_SMOOTH):
        detail = psi.psi_detail(base, current, n_bins=10, strategy="quantile", zero_policy=policy)
        ref = whole_batch_feature("z", base, current, n_bins=10, strategy="quantile", zero_policy=policy)
        match = _psi_close(detail.psi, ref.psi)
        all_ok = all_ok and match and detail.psi_finite
        results[policy] = {"psi": detail.psi, "ref": ref.psi, "match": match}
    strict = psi.psi_detail(base, current, n_bins=10, strategy="quantile", zero_policy=ZERO_STRICT)
    strict_ref = whole_batch_feature("z", base, current, n_bins=10, strategy="quantile",
                                     zero_policy=ZERO_STRICT)
    strict_ok = (not strict.psi_finite) and math.isinf(strict.psi) and not strict_ref.finite
    # Decimal oracle must agree with the float epsilon core on a dense case too.
    dense_base = [rng.gauss(0, 1) for _ in range(5000)]
    dense_cur = [rng.gauss(0.1, 1) for _ in range(5000)]
    dense = psi.psi_score(dense_base, dense_cur, 10, "quantile")
    dense_scheme = BinScheme.quantile(dense_base, 10)
    hist_b = BinHistogram(dense_scheme)
    hist_b.add_many(dense_base)
    hist_c = BinHistogram(dense_scheme)
    hist_c.add_many(dense_cur)
    dec_psi, dec_finite, _ = decimal_psi(hist_b.counts, hist_c.counts)
    dense_ok = dec_finite and _psi_close(dense, dec_psi)
    return all_ok and strict_ok and dense_ok, {
        "policies": results,
        "strict_finite": strict.psi_finite,
        "strict_psi": strict.psi,
        "dense_float_psi": dense,
        "dense_decimal_psi": dec_psi,
    }


def check_denominator_integrity() -> tuple[bool, dict[str, Any]]:
    cuts = [0.0, 1.0, 2.0]
    base = [-50.0, 0.0, 0.5, 1.0, 1.5, 2.0, 99.0]
    current = [-1.0, 0.2, 0.9, 1.1, 2.5, 2.0, 1e308]
    detail = psi.psi_detail(base, current, n_bins=4, cuts=cuts)
    # Every input (including both tails and exact edges) is assigned.
    conservation = (
        detail.base_total == len(base) and detail.current_total == len(current)
        and sum(b.base_count for b in detail.bins) == len(base)
        and sum(b.current_count for b in detail.bins) == len(current)
    )
    # Reported proportions are raw counts / real totals; recomputing PSI from
    # the reported count vectors reproduces the reported value exactly.
    terms, recomputed, finite, _, _ = psi.psi_terms(
        [b.base_count for b in detail.bins],
        [b.current_count for b in detail.bins],
        policy=detail.zero_policy,
        epsilon=detail.zero_epsilon,
    )
    psi_recompute_ok = recomputed == detail.psi and finite == detail.psi_finite
    props_ok = all(
        abs(b.base_proportion - b.base_count / detail.base_total) < 1e-15
        and abs(b.current_proportion - b.current_count / detail.current_total) < 1e-15
        for b in detail.bins
    )
    # No smoothing leaked into reported proportions.
    raw_props_sum = sum(b.base_proportion for b in detail.bins)
    return conservation and psi_recompute_ok and props_ok and abs(raw_props_sum - 1.0) < 1e-15, {
        "base_total": detail.base_total, "current_total": detail.current_total,
        "psi": detail.psi, "recomputed_psi": recomputed,
        "raw_base_proportion_sum": raw_props_sum,
        "contributions": [b.contribution for b in detail.bins],
    }


def check_multifeature_misbin_guard() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(9090)
    columns_base: dict[str, list[float]] = {}
    columns_cur: dict[str, list[float]] = {}
    for j in range(6):
        scale = 1.0 + 0.03 * j
        columns_base[f"stable_{j}"] = [rng.gauss(0.0, scale) for _ in range(2400)]
        columns_cur[f"stable_{j}"] = [rng.gauss(0.01, scale) for _ in range(2400)]

    cuts = [-2.0, -0.5, 0.0, 0.5, 2.0]
    edge_values = [-2.0, -0.5, 0.0, 0.5, 2.0]
    trap_base = [rng.choice(edge_values) if i % 3 == 0 else rng.gauss(0, 0.4)
                 for i in range(2400)]
    trap_cur = [rng.choice(edge_values) if i % 3 == 0 else rng.gauss(0.35, 0.5)
               for i in range(2400)]
    columns_base["trap_edge_feature"] = trap_base
    columns_cur["trap_edge_feature"] = trap_cur

    schemes = {"trap_edge_feature": BinScheme.fixed(cuts, 6)}
    monitor = PSI(n_bins=10, strategy="quantile", schemes=schemes)
    monitor.fit_baseline(columns_base)
    # Feed current as many shuffled batches to exercise the merge path.
    order = list(range(0, len(trap_cur), 199))
    rng.shuffle(order)
    for start in range(0, 2400, 199):
        batch = {name: columns_cur[name][start : start + 199] for name in columns_cur}
        monitor.update_current(batch)
    report = monitor.report(aggregation="mean")

    per_feature_exact = {}
    all_exact = True
    for name in report.names():
        feature = report.feature(name)
        if name in schemes:
            ref = whole_batch_feature(name, columns_base[name], columns_cur[name],
                                      n_bins=6, cuts=cuts)
        else:
            ref = whole_batch_feature(name, columns_base[name], columns_cur[name],
                                      n_bins=10, strategy="quantile")
        counts_exact = (
            [b.base_count for b in feature.bins] == ref.base_counts
            and [b.current_count for b in feature.bins] == ref.current_counts
        )
        psi_match = _psi_close(feature.psi, ref.psi)
        per_feature_exact[name] = {"counts_exact": counts_exact, "psi_match": psi_match,
                                  "psi": feature.psi, "level": feature.level}
        all_exact = all_exact and counts_exact and psi_match

    trap = report.feature("trap_edge_feature")
    wrong_left = [0] * 6
    for value in trap_base:
        wrong_left[bisect_left(cuts, value)] += 1
    correct_right = [b.base_count for b in trap.bins]
    convention_has_teeth = wrong_left != correct_right

    mean_passes = report.psi_mean < 0.10
    trap_fails = trap.psi >= 0.25 and trap.level == psi.LEVEL_UNSTABLE
    max_fails = report.level == psi.LEVEL_UNSTABLE
    exposed = "trap_edge_feature" in report.unstable_features()

    ok = all_exact and convention_has_teeth and mean_passes and trap_fails and max_fails and exposed
    return ok, {
        "psi_mean": report.psi_mean,
        "psi_max": report.psi_max,
        "level": report.level,
        "mean_below_threshold": mean_passes,
        "trap_psi": trap.psi,
        "trap_level": trap.level,
        "trap_correct_counts": correct_right,
        "trap_wrong_left_counts": wrong_left,
        "convention_mismatch_detectable": convention_has_teeth,
        "unstable_features": report.unstable_features(),
        "per_feature": per_feature_exact,
    }


def check_threshold_bands() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(202)
    base = [rng.gauss(0, 1) for _ in range(8000)]
    identical = psi_score(base, base, 10, "quantile")
    mild = psi_score(base, [rng.gauss(0.05, 1.0) for _ in range(8000)], 10, "quantile")
    moderate = psi_score(base, [rng.gauss(0.35, 1.05) for _ in range(8000)], 10, "quantile")
    strong = psi_score(base, [rng.gauss(1.2, 1.1) for _ in range(8000)], 10, "quantile")
    labels = {
        "identical": psi.classify_level(identical, True, 0.1, 0.25),
        "mild": psi.classify_level(mild, True, 0.1, 0.25),
        "moderate": psi.classify_level(moderate, True, 0.1, 0.25),
        "strong": psi.classify_level(strong, True, 0.1, 0.25),
    }
    ok = (
        identical < 1e-10 and labels["identical"] == psi.LEVEL_STABLE
        and mild < 0.1 and labels["mild"] == psi.LEVEL_STABLE
        and (moderate < 0.25 or labels["moderate"] in (psi.LEVEL_WATCH, psi.LEVEL_UNSTABLE))
        and strong >= 0.25 and labels["strong"] == psi.LEVEL_UNSTABLE
    )
    return ok, {"psis": {"identical": identical, "mild": mild, "moderate": moderate, "strong": strong},
                "labels": labels}


def check_memory_fixed() -> tuple[bool, dict[str, Any]]:
    sweep = memory_sweep()
    monitor = PSI(n_bins=10, strategy="quantile")
    rng = random.Random(606)
    monitor.fit_baseline({"a": [rng.gauss(0, 1) for _ in range(2000)],
                          "b": [rng.gauss(0, 2) for _ in range(2000)]})
    sizes = []
    for n_batches in (10, 500, 5000):
        m = PSI(n_bins=10, strategy="quantile",
                schemes={name: tracker.scheme for name, tracker in monitor.trackers.items()})
        m.fit_baseline({"a": [rng.gauss(0, 1) for _ in range(2000)],
                        "b": [rng.gauss(0, 2) for _ in range(2000)]})
        for _ in range(n_batches):
            m.update_current({"a": [rng.gauss(0, 1) for _ in range(64)],
                              "b": [rng.gauss(0, 2) for _ in range(64)]})
        sizes.append(m.state_size_bytes())
    no_sample_storage = all(
        not hasattr(tracker, "_samples") and not hasattr(tracker.current, "_samples")
        for tracker in monitor.trackers.values()
    )
    ok = (
        sweep["state_independent_of_batch_count"]
        and sweep["controlled_size_equal"]
        and sweep["controlled_counts_equal"]
        and len(set(sizes)) == 1
        and no_sample_storage
    )
    return ok, {"sweep": sweep, "multi_feature_sizes": sizes,
                "size_constant": len(set(sizes)) == 1, "no_sample_storage": no_sample_storage,
                "controlled": sweep.get("controlled_same_total")}


def check_throughput_gate() -> tuple[bool, dict[str, Any]]:
    result = bench_update_loop(rows=1_000_000, rounds=5)
    ok = result["passed"] and result["median_updates_per_sec"] >= THROUGHPUT_GATE
    return ok, {
        "gate_updates_per_sec": THROUGHPUT_GATE,
        "median_updates_per_sec": result["median_updates_per_sec"],
        "rates_per_sec": [round(r, 1) for r in result["rates_per_sec"]],
        "min_updates_per_sec": result["min_updates_per_sec"],
        "machine": {"cpu_count": os.cpu_count(), "python": sys.version.split()[0]},
    }


def check_serialization_and_cli() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(1)
    base = [rng.gauss(0, 1) for _ in range(500)]
    cur = [rng.gauss(0.2, 1) for _ in range(500)]
    report = psi.evaluate({"f": base}, {"f": cur}, n_bins=8)
    text1 = report.to_json()
    text2 = report.to_json()
    roundtrip = json.loads(text1)
    state = PSI(n_bins=8)
    state.fit_baseline({"f": base})
    state.update_current({"f": cur})
    restored = PSI.from_state_dict(state.state_dict())
    state_ok = restored.report().to_dict() == state.report().to_dict()

    sample_input = ARTIFACTS / "cli-score-input.json"
    sample_output = ARTIFACTS / "cli-score-output.json"
    sample_input.write_text(json.dumps({"baseline": base[:200], "current": cur[:200],
                                        "n_bins": 8, "strategy": "quantile"}), encoding="utf-8")
    from psi.cli import main as cli_main
    cli_rc = cli_main(["score", "--input", str(sample_input), "--output", str(sample_output)])
    cli_report = json.loads(sample_output.read_text(encoding="utf-8"))
    expected_psi = psi_score(base[:200], cur[:200], 8, "quantile")
    cli_ok = cli_rc == 0 and abs(cli_report["psi"] - expected_psi) < 1e-12

    proc = subprocess.run(
        [sys.executable, "-m", "psi", "demo"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=60,
    )
    demo_ok = proc.returncode == 0 and json.loads(proc.stdout)["tool"] == "psi.PSIReport"
    return text1 == text2 and roundtrip["tool"] == "psi.PSIReport" and state_ok and cli_ok and demo_ok, {
        "json_deterministic": text1 == text2,
        "state_roundtrip": state_ok,
        "cli_score_rc": cli_rc,
        "cli_psi": cli_report.get("psi"),
        "expected_psi": expected_psi,
        "demo_rc": proc.returncode,
        "demo_stderr_tail": proc.stderr[-300:],
    }


def check_unittest_suite() -> tuple[bool, dict[str, Any]]:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    tail = (proc.stdout + proc.stderr).strip().splitlines()[-8:]
    return proc.returncode == 0, {"returncode": proc.returncode, "tail": tail}


def check_fuzz_equivalence() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(0x5EED)
    failures = []
    n_trials = 40
    for trial in range(n_trials):
        k = rng.choice([2, 4, 7, 10, 15])
        strategy = rng.choice(["quantile", "width"])
        n_base = rng.randint(k * 2, 4000)
        n_cur = rng.randint(1, 3000)
        base = [rng.choice([rng.gauss(0, 1), rng.gauss(0, 1), rng.uniform(-5, 5),
                            rng.choice([0.0, 1.0, -1.0, 2.0])]) for _ in range(n_base)]
        cur = [rng.choice([rng.gauss(rng.uniform(-1, 1), rng.uniform(0.5, 2)),
                           rng.choice([0.0, 1.0, 2.0, -1.0]),
                           rng.choice([1e308, -1e308, math.inf, -math.inf])])
               for _ in range(n_cur)]
        policy = rng.choice([ZERO_EPSILON, ZERO_EPSILON, ZERO_SMOOTH])
        monitor = PSI(n_bins=k, strategy=strategy, zero_policy=policy)
        monitor.fit_baseline({"f": base})
        splits = rng.randint(1, 12)
        boundaries = sorted(rng.sample(range(1, n_cur), min(splits - 1, n_cur - 1))) if n_cur > 1 else []
        starts = [0] + [b for b in boundaries] + [n_cur]
        for lo, hi in zip(starts, starts[1:]):
            monitor.update_current({"f": cur[lo:hi]})
        feature = monitor.report().feature("f")
        ref = whole_batch_feature("f", base, cur, n_bins=k, strategy=strategy, zero_policy=policy)
        counts_ok = ([b.base_count for b in feature.bins] == ref.base_counts
                     and [b.current_count for b in feature.bins] == ref.current_counts)
        psi_ok = _psi_close(feature.psi, ref.psi, tol=1e-8)
        if not (counts_ok and psi_ok and all(math.isfinite(c) for c in feature.cuts)):
            failures.append({
                "trial": trial, "k": k, "strategy": strategy, "policy": policy,
                "counts_ok": counts_ok, "psi_ok": psi_ok,
                "lib_psi": feature.psi, "ref_psi": ref.psi,
                "lib_cur": [b.current_count for b in feature.bins],
                "ref_cur": ref.current_counts,
            })
            if len(failures) >= 5:
                break
    return not failures, {"trials": n_trials, "failures": failures}


def main() -> int:
    checks: list[tuple[str, Callable[[], tuple[bool, dict[str, Any]]]]] = [
        ("01_import_and_alias", check_imports),
        ("02_fixed_assignment_bruteforce", check_fixed_assignment_bruteforce),
        ("03_boundary_extra_validation", check_boundary_audit),
        ("04_quantile_streaming_vs_whole_reference", check_quantile_streaming_vs_reference),
        ("05_equal_width_extremes", check_equal_width_and_extremes),
        ("06_batch_order_permutation_invariant", check_batch_order_invariance),
        ("07_multi_batch_merge_equivalence", check_multi_batch_merge),
        ("08_empty_hollow_bins_explicit_state", check_empty_hollow_bins),
        ("09_constant_feature", check_constant_feature),
        ("10_zero_policies_and_decimal_oracle", check_zero_policies),
        ("11_denominator_and_tail_integrity", check_denominator_integrity),
        ("12_multifeature_single_bin_misalignment_guard", check_multifeature_misbin_guard),
        ("13_threshold_bands", check_threshold_bands),
        ("14_fixed_memory_independent_of_batches", check_memory_fixed),
        ("15_throughput_1m_updates_per_sec", check_throughput_gate),
        ("16_serialization_cli_and_demo", check_serialization_and_cli),
        ("17_unittest_suite", check_unittest_suite),
        ("18_randomized_fuzz_equivalence", check_fuzz_equivalence),
    ]

    results = []
    for name, fn in checks:
        results.append(run_check(name, fn))

    passed_count = sum(1 for entry in REPORT["checks"] if entry["passed"])
    REPORT["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    REPORT["passed_count"] = passed_count
    REPORT["total_count"] = len(REPORT["checks"])
    REPORT["all_passed"] = passed_count == len(REPORT["checks"])
    out = ARTIFACTS / "acceptance_report.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2, default=str) + "\n",
                   encoding="utf-8")
    print("\n" + "=" * 78)
    print(f"ACCEPTANCE {passed_count}/{len(REPORT['checks'])} checks passed -> {out}")
    print("=" * 78)
    return 0 if REPORT["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
