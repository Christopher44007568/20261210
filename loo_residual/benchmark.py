"""Deterministic correctness audit and latency/state benchmark."""

from __future__ import annotations

import math
import platform
import random
import sys
import time
from typing import Any, Sequence

from .detector import LeaveOneOutResidualDetector, analyze_rows
from .parsing import normalize_samples
from .reference import reference_loo_feature
from .stats import WeightedLOOAccumulator

LATENCY_LIMIT_MS = 5.0


def percentile(values: Sequence[float], quantile: float) -> float:
    if not values:
        raise ValueError("empty percentile input")
    ordered = sorted(values)
    rank = max(1, math.ceil(quantile * len(ordered)))
    return ordered[rank - 1]


def make_validation_dataset(seed: int = 20261210) -> tuple[list[str], list[list[Any]], list[str], list[float]]:
    rng = random.Random(seed)
    feature_names = ["signal", "constant_column", "missing_heavy", "weighted"]
    rows: list[list[Any]] = []
    ids: list[str] = []
    weights: list[float] = []

    for index in range(18):
        rows.append(
            [
                rng.gauss(0.0, 1.0),
                3.0,
                rng.gauss(2.0, 1.0) if index % 4 != 0 else None,
                rng.gauss(10.0, 2.0),
            ]
        )
        ids.append(f"base-{index:02d}")
        weights.append(rng.choice([0.5, 1.0, 1.0, 2.0]))

    rows.append([12.0, 3.0, None, 10.0])
    ids.append("outlier-signal")
    weights.append(1.0)

    rows.append([0.2, 9.0, 2.0, 10.0])
    ids.append("constant-column-outlier")
    weights.append(1.0)

    rows.append([None, 3.0, None, 30.0])
    ids.append("sparse-high-weight")
    weights.append(2.0)

    duplicate = list(rows[0])
    rows.append(duplicate)
    ids.append("duplicate-base-00")
    weights.append(weights[0])

    rows.append([999.0, 3.0, 999.0, 999.0])
    ids.append("zero-weight-extreme")
    weights.append(0.0)

    return feature_names, rows, ids, weights


def _max_reference_error(report, samples, names) -> tuple[float, int]:
    by_id = report.by_id()
    max_error = 0.0
    comparisons = 0
    for sample_index, sample in enumerate(samples):
        row = by_id[sample.uid]
        for feature_index, _ in enumerate(names):
            expected = reference_loo_feature(samples, sample_index, feature_index)
            actual = row.features[feature_index]
            comparisons += 1
            pairs = (
                ("loo_mean", expected["loo_mean"], actual.loo_mean),
                ("residual", expected["residual"], actual.residual),
                ("loo_variance", expected["loo_variance"], actual.loo_variance),
                ("loo_scale", expected["loo_scale"], actual.loo_scale),
            )
            for label, expected_value, actual_value in pairs:
                if expected_value is None or actual_value is None:
                    if expected_value != actual_value:
                        max_error = max(max_error, 1.0)
                    continue
                scale = max(1.0, abs(expected_value), abs(actual_value))
                max_error = max(max_error, abs(expected_value - actual_value) / scale)
    return max_error, comparisons


def _affine_rows(rows: Sequence[Sequence[Any]], scale: float, shift: float) -> list[list[Any]]:
    transformed: list[list[Any]] = []
    for row in rows:
        transformed.append(
            [None if value is None else scale * float(value) + shift for value in row]
        )
    return transformed


def _state_growth_check() -> dict[str, Any]:
    points: list[dict[str, Any]] = []
    for dimension in (16, 64, 256):
        rng = random.Random(1000 + dimension)
        accumulator = WeightedLOOAccumulator([f"feature_{index}" for index in range(dimension)])
        for _ in range(1000):
            accumulator.add_sample(
                [rng.gauss(0.0, 1.0) for _ in range(dimension)],
                rng.choice([0.5, 1.0, 2.0]),
            )
        points.append(
            {
                "features": dimension,
                "state_bytes": accumulator.state_size_bytes(),
                "bytes_per_feature": accumulator.state_size_bytes() / dimension,
            }
        )

    accumulator = WeightedLOOAccumulator([f"feature_{index}" for index in range(32)])
    rng = random.Random(42)
    first_rows = [[rng.gauss(0.0, 1.0) for _ in range(32)] for _ in range(100)]
    for row in first_rows:
        accumulator.add_sample(row)
    size_after_100 = accumulator.state_size_bytes()
    for _ in range(900):
        accumulator.add_sample([rng.gauss(0.0, 1.0) for _ in range(32)])
    size_after_1000 = accumulator.state_size_bytes()

    return {
        "points": points,
        "state_bytes_after_100": size_after_100,
        "state_bytes_after_1000": size_after_1000,
        "sample_count_independent": size_after_100 == size_after_1000,
        "grows_with_features": all(
            points[index + 1]["state_bytes"] > points[index]["state_bytes"]
            for index in range(len(points) - 1)
        ),
    }


def _latency_check(updates: int, features: int, warmup: int, batch_size: int) -> dict[str, Any]:
    rng = random.Random(99)
    rows = [
        [rng.gauss(0.0, 1.0) for _ in range(features)]
        for _ in range(warmup + updates)
    ]
    weights = [rng.choice([0.5, 1.0, 1.0, 2.0]) for _ in range(warmup + updates)]
    names = [f"feature_{index}" for index in range(features)]

    detector = LeaveOneOutResidualDetector(feature_names=names)
    for index in range(warmup):
        detector.update(rows[index], weights[index])

    times_ms: list[float] = []
    start_index = warmup
    for offset in range(updates):
        index = start_index + offset
        started = time.perf_counter_ns()
        detector.update(rows[index], weights[index])
        times_ms.append((time.perf_counter_ns() - started) / 1_000_000.0)

    batch_detector = LeaveOneOutResidualDetector(feature_names=names)
    batch_rows = [
        [rng.gauss(0.0, 1.0) for _ in range(features)]
        for _ in range(batch_size)
    ]
    batch_times_ms: list[float] = []
    batch_calls = 200
    for call in range(batch_calls):
        started = time.perf_counter_ns()
        batch_detector.update_many(batch_rows)
        batch_times_ms.append((time.perf_counter_ns() - started) / 1_000_000.0)

    return {
        "one_row_updates": updates,
        "features": features,
        "warmup": warmup,
        "single_update_mean_ms": sum(times_ms) / len(times_ms),
        "single_update_p50_ms": percentile(times_ms, 0.50),
        "single_update_p95_ms": percentile(times_ms, 0.95),
        "single_update_p99_ms": percentile(times_ms, 0.99),
        "single_update_max_ms": max(times_ms),
        "latency_limit_ms": LATENCY_LIMIT_MS,
        "single_update_samples_processed": detector.accumulator.sample_count,
        "batch_size": batch_size,
        "batch_calls": batch_calls,
        "batch_samples_processed": batch_detector.accumulator.sample_count,
        "batch_update_p99_ms": percentile(batch_times_ms, 0.99),
    }


def run_benchmark(
    updates: int = 3000,
    features: int = 64,
    warmup: int = 300,
    batch_size: int = 64,
) -> dict[str, Any]:
    feature_names, rows, ids, weights = make_validation_dataset()
    names, samples = normalize_samples(
        rows, feature_names=feature_names, weights=weights, ids=ids
    )

    report = analyze_rows(
        rows,
        weights=weights,
        ids=ids,
        feature_names=names,
        threshold=3.0,
        aggregation="max",
    )
    max_reference_error, comparisons = _max_reference_error(report, samples, names)
    reference_ok = max_reference_error < 1e-8

    permutation_rng = random.Random(12345)
    permutation = list(range(len(rows)))
    permutation_rng.shuffle(permutation)
    shuffled_rows = [rows[index] for index in permutation]
    shuffled_ids = [ids[index] for index in permutation]
    shuffled_weights = [weights[index] for index in permutation]
    shuffled_report = analyze_rows(
        shuffled_rows,
        weights=shuffled_weights,
        ids=shuffled_ids,
        feature_names=names,
        threshold=3.0,
    )
    original_by_id = report.by_id()
    shuffled_by_id = shuffled_report.by_id()
    order_alert_mismatches = [
        uid
        for uid in ids
        if original_by_id[uid].alert != shuffled_by_id[uid].alert
    ]
    order_score_diff = max(
        abs(original_by_id[uid].score - shuffled_by_id[uid].score)
        for uid in ids
        if math.isfinite(original_by_id[uid].score)
        and math.isfinite(shuffled_by_id[uid].score)
    )
    order_ok = not order_alert_mismatches and order_score_diff < 1e-8

    affine_checks: list[dict[str, Any]] = []
    affine_ok = True
    original_top5 = report.ranking[:5]
    original_alerts = set(report.alert_ids)
    for scale, shift in ((2.0, 0.0), (-3.0, 7.0), (100.0, -1000.0), (0.01, 100.0)):
        transformed = _affine_rows(rows, scale, shift)
        transformed_report = analyze_rows(
            transformed,
            weights=weights,
            ids=ids,
            feature_names=names,
            threshold=3.0,
        )
        transformed_top5 = transformed_report.ranking[:5]
        top_matches = original_top5 == transformed_top5
        alert_sets_match = original_alerts == set(transformed_report.alert_ids)
        score_drift = 0.0
        transformed_by_id = transformed_report.by_id()
        for uid in ids:
            original_score = original_by_id[uid].score
            transformed_score = transformed_by_id[uid].score
            if math.isfinite(original_score) and math.isfinite(transformed_score):
                score_drift = max(
                    score_drift,
                    abs(original_score - transformed_score)
                    / max(1.0, abs(original_score), abs(transformed_score)),
                )
        affine_checks.append(
            {
                "scale": scale,
                "shift": shift,
                "top5_original": original_top5,
                "top5_transformed": transformed_top5,
                "top5_matches": top_matches,
                "alert_sets_match": alert_sets_match,
                "max_relative_score_drift": score_drift,
            }
        )
        affine_ok = affine_ok and top_matches and alert_sets_match

    duplicate_id = "duplicate-base-00"
    original_duplicate_id = "base-00"
    duplicate_ok = (
        report.n_samples == len(ids)
        and len({row.uid for row in report.rows}) == len(ids)
        and original_duplicate_id in original_by_id
        and duplicate_id in original_by_id
        and original_by_id[duplicate_id].index != original_by_id[original_duplicate_id].index
    )

    state_check = _state_growth_check()
    latency = _latency_check(updates, features, warmup, batch_size)
    latency_ok = latency["single_update_p99_ms"] < LATENCY_LIMIT_MS
    batch_ok = latency["batch_update_p99_ms"] < LATENCY_LIMIT_MS

    checks = {
        "loo_matches_recompute_reference": reference_ok,
        "reordered_alerts_and_scores_stable": order_ok,
        "affine_scale_shift_preserves_ranking": affine_ok,
        "duplicate_occurrences_keep_identity": duplicate_ok,
        "state_grows_only_with_features": state_check["grows_with_features"]
        and state_check["sample_count_independent"],
        "single_update_p99_under_5ms": latency_ok,
        "batch64_update_p99_under_5ms": batch_ok,
        "latency_measurements_process_expected_rows": (
            latency["single_update_samples_processed"] == warmup + updates
            and latency["batch_samples_processed"]
            == latency["batch_calls"] * batch_size
        ),
    }

    return {
        "passed": all(checks.values()),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": __import__("os").cpu_count(),
        "dataset": {
            "n_samples": len(rows),
            "n_features": len(names),
            "ids": ids,
        },
        "reference": {
            "comparisons": comparisons,
            "max_relative_error": max_reference_error,
            "tolerance": 1e-8,
        },
        "ordering": {
            "alert_mismatches": order_alert_mismatches,
            "max_score_abs_diff": order_score_diff,
            "checks": checks,
        },
        "affine": affine_checks,
        "duplicate_identity_ok": duplicate_ok,
        "state": state_check,
        "latency": latency,
        "checks": checks,
    }
