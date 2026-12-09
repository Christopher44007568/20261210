from __future__ import annotations

import json
import math
import random
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from loo_residual import (
    LeaveOneOutResidualDetector,
    WeightedLOOAccumulator,
    analyze_rows,
    normalize_samples,
)
from loo_residual.benchmark import percentile
from loo_residual.reference import reference_loo_feature

ROOT = Path(__file__).resolve().parents[1]


def close(expected: float | None, actual: float | None, tolerance: float = 1e-9) -> bool:
    if expected is None or actual is None:
        return expected is actual
    if math.isinf(expected) or math.isinf(actual):
        return math.isinf(expected) and math.isinf(actual) and expected > 0
    scale = max(1.0, abs(expected), abs(actual))
    return abs(expected - actual) <= tolerance * scale


def random_dataset(seed: int = 7, n: int = 36, d: int = 5):
    rng = random.Random(seed)
    names = [f"feature_{index}" for index in range(d)]
    rows: list[list[object]] = []
    ids: list[str] = []
    weights: list[float] = []
    for index in range(n):
        row = [rng.gauss(0.0, 1.0) for _ in range(d)]
        if index % 5 == 0:
            row[rng.randrange(d)] = None
        if index % 7 == 0:
            row[0] = 9.0 + rng.random()
        rows.append(row)
        ids.append(f"sample-{index:03d}")
        weights.append(rng.choice([0.25, 0.5, 1.0, 1.0, 2.0, 3.0]))
    rows.append(list(rows[0]))
    ids.append("duplicate-of-000")
    weights.append(weights[0])
    return names, rows, ids, weights


class LOOReferenceTests(unittest.TestCase):
    def test_every_statistic_matches_explicit_recompute(self):
        names, rows, ids, weights = random_dataset()
        report = analyze_rows(
            rows, weights=weights, ids=ids, feature_names=names, threshold=4.0
        )
        _, samples = normalize_samples(
            rows, feature_names=names, weights=weights, ids=ids
        )
        by_id = report.by_id()
        max_error = 0.0
        comparisons = 0

        for sample_index, sample in enumerate(samples):
            row = by_id[sample.uid]
            self.assertEqual(row.index, sample_index)
            for feature_index, name in enumerate(names):
                expected = reference_loo_feature(samples, sample_index, feature_index)
                actual = row.features[feature_index]
                self.assertEqual(actual.name, name)
                comparisons += 1
                for expected_key, actual_value in (
                    ("loo_mean", actual.loo_mean),
                    ("residual", actual.residual),
                    ("loo_variance", actual.loo_variance),
                    ("loo_scale", actual.loo_scale),
                    ("z_score", actual.z_score),
                ):
                    expected_value = expected[expected_key]
                    self.assertTrue(
                        close(expected_value, actual_value),
                        msg=(
                            f"{sample.uid}/{name} {expected_key}: "
                            f"reference={expected_value!r} actual={actual_value!r}"
                        ),
                    )
                    if expected_value is not None and actual_value is not None and math.isfinite(
                        expected_value
                    ) and math.isfinite(actual_value):
                        max_error = max(
                            max_error,
                            abs(expected_value - actual_value)
                            / max(1.0, abs(expected_value), abs(actual_value)),
                        )

        self.assertGreater(comparisons, 100)
        self.assertLess(max_error, 1e-9)

    def test_weighted_loo_uses_weight_not_row_count(self):
        names = ["weighted"]
        rows = [[0.0], [10.0], [20.0]]
        weights = [1.0, 1.0, 3.0]
        report = analyze_rows(rows, weights=weights, ids=["target", "a", "b"], feature_names=names)
        target = report.by_id()["target"].features[0]
        self.assertAlmostEqual(target.loo_mean, 17.5, places=12)
        self.assertAlmostEqual(target.residual, -17.5, places=12)
        self.assertAlmostEqual(target.leave_out_weight, 4.0, places=12)

    def test_zero_weight_occurrence_does_not_change_stats(self):
        rows = [[0.0], [10.0], [100.0]]
        weights = [1.0, 1.0, 0.0]
        report = analyze_rows(rows, weights=weights, ids=["target", "other", "ignored"], feature_names=["x"])
        target = report.by_id()["target"].features[0]
        self.assertAlmostEqual(target.loo_mean, 10.0)
        self.assertAlmostEqual(target.residual, -10.0)


class OrderAndInvarianceTests(unittest.TestCase):
    def test_reorder_same_data_has_same_alerts_and_scores(self):
        names, rows, ids, weights = random_dataset(seed=11)
        original = analyze_rows(
            rows, weights=weights, ids=ids, feature_names=names, threshold=3.5
        )
        rng = random.Random(99)
        permutation = list(range(len(rows)))
        rng.shuffle(permutation)
        shuffled = analyze_rows(
            [rows[index] for index in permutation],
            weights=[weights[index] for index in permutation],
            ids=[ids[index] for index in permutation],
            feature_names=names,
            threshold=3.5,
        )
        original_by_id = original.by_id()
        shuffled_by_id = shuffled.by_id()
        self.assertEqual(set(original_by_id), set(shuffled_by_id))

        alert_differences = []
        score_drift = 0.0
        for uid in ids:
            before = original_by_id[uid]
            after = shuffled_by_id[uid]
            if before.alert != after.alert:
                alert_differences.append(uid)
            if math.isfinite(before.score) and math.isfinite(after.score):
                score_drift = max(
                    score_drift,
                    abs(before.score - after.score)
                    / max(1.0, abs(before.score), abs(after.score)),
                )
        self.assertEqual(alert_differences, [])
        self.assertLess(score_drift, 1e-10)

    def test_scale_and_translation_preserve_ranking_and_alerts(self):
        names = ["signal", "constant"]
        rows = [
            [0.0, 4.0],
            [1.0, 4.0],
            [-1.0, 4.0],
            [0.5, 4.0],
            [0.2, 4.0],
            [18.0, 4.0],
            [0.1, 9.0],
        ]
        ids = ["n0", "n1", "n2", "n3", "n4", "signal_out", "constant_out"]
        original = analyze_rows(rows, ids=ids, feature_names=names, threshold=3.0)
        expected_top = ["constant_out", "signal_out"]
        self.assertEqual(original.ranking[:2], expected_top)
        self.assertEqual(set(original.alert_ids), {"signal_out", "constant_out"})

        for scale, shift in ((2.0, 10.0), (-4.0, -7.0), (1000.0, -5000.0), (0.25, 33.0)):
            transformed = [
                [None if value is None else scale * value + shift for value in row]
                for row in rows
            ]
            moved = analyze_rows(
                transformed, ids=ids, feature_names=names, threshold=3.0
            )
            self.assertEqual(moved.ranking[:2], expected_top, msg=(scale, shift))
            self.assertEqual(set(moved.alert_ids), {"signal_out", "constant_out"})
            for uid in ids:
                before = original.by_id()[uid].features[0]
                after = moved.by_id()[uid].features[0]
                if before.z_score is not None and after.z_score is not None:
                    if math.isinf(before.z_score):
                        self.assertTrue(math.isinf(after.z_score))
                    else:
                        self.assertAlmostEqual(before.z_score, after.z_score, places=8)

    def test_quantile_alerts_are_order_independent(self):
        names, rows, ids, weights = random_dataset(seed=13, n=80, d=3)
        kwargs = dict(
            weights=weights, ids=ids, feature_names=names, alert_quantile=0.95
        )
        first = analyze_rows(rows, **kwargs)
        rng = random.Random(5)
        order = list(range(len(rows)))
        rng.shuffle(order)
        second = analyze_rows(
            [rows[i] for i in order],
            weights=[weights[i] for i in order],
            ids=[ids[i] for i in order],
            feature_names=names,
            alert_quantile=0.95,
        )
        self.assertEqual(set(first.alert_ids), set(second.alert_ids))
        self.assertIsNotNone(first.quantile_cutoff)
        self.assertIsNotNone(second.quantile_cutoff)
        self.assertAlmostEqual(first.quantile_cutoff, second.quantile_cutoff, places=12)


class EdgeCaseTests(unittest.TestCase):
    def test_mapping_columns_align_by_name_despite_key_order(self):
        rows = [
            {"id": "a", "a": 1.0, "b": 2.0},
            {"id": "b", "b": 4.0, "a": 3.0},
            {"id": "out", "a": 10.0, "b": 20.0},
        ]
        report = analyze_rows(rows, threshold=3.0)
        self.assertEqual(report.feature_names, ["a", "b"])
        a_values = [row.features[0].value for row in report.rows]
        b_values = [row.features[1].value for row in report.rows]
        self.assertEqual(a_values, [1.0, 3.0, 10.0])
        self.assertEqual(b_values, [2.0, 4.0, 20.0])
        self.assertEqual(report.ranking[0], "out")

    def test_constant_column_with_and_without_outlier(self):
        constant_rows = [[2.0], [2.0], [2.0], [2.0]]
        report = analyze_rows(constant_rows, ids=["a", "b", "c", "d"], feature_names=["c"])
        self.assertEqual(report.n_alerts, 0)
        for row in report.rows:
            feature = row.features[0]
            self.assertEqual(feature.residual, 0.0)
            self.assertFalse(feature.constant_exclusion)
            self.assertEqual(row.score, 0.0)

        outlier_rows = [[0.0], [0.0], [0.0], [0.0], [10.0]]
        outlier_report = analyze_rows(
            outlier_rows, ids=["a", "b", "c", "d", "out"], feature_names=["c"]
        )
        outlier = outlier_report.by_id()["out"]
        self.assertTrue(outlier.features[0].constant_exclusion)
        self.assertTrue(math.isinf(outlier.score))
        self.assertTrue(outlier.alert)
        self.assertEqual(outlier_report.ranking[0], "out")

    def test_small_samples_do_not_crash(self):
        one = analyze_rows([[3.0]], ids=["only"], feature_names=["x"])
        only = one.by_id()["only"].features[0]
        self.assertTrue(only.present)
        self.assertFalse(only.supported)
        self.assertEqual(only.score, 0.0)
        self.assertFalse(one.by_id()["only"].alert)

        two = analyze_rows([[0.0], [10.0]], ids=["left", "right"], feature_names=["x"])
        self.assertEqual(two.n_samples, 2)
        self.assertTrue(two.by_id()["left"].alert)
        self.assertTrue(two.by_id()["right"].alert)
        for row in two.rows:
            self.assertTrue(row.features[0].constant_exclusion)

    def test_missing_values_are_feature_local(self):
        rows = [[1.0, None], [2.0, 5.0], [None, 7.0], [4.0, 9.0]]
        weights = [1.0, 1.0, 2.0, 1.0]
        report = analyze_rows(rows, weights=weights, ids=["r0", "r1", "r2", "r3"], feature_names=["a", "b"])
        _, samples = normalize_samples(rows, feature_names=["a", "b"], weights=weights)
        for sample_index, sample in enumerate(samples):
            row = report.rows[sample_index]
            for feature_index in range(2):
                expected = reference_loo_feature(samples, sample_index, feature_index)
                actual = row.features[feature_index]
                if expected["present"]:
                    self.assertTrue(close(expected["residual"], actual.residual))
                    self.assertTrue(close(expected["loo_variance"], actual.loo_variance))
                else:
                    self.assertFalse(actual.present)
                    self.assertIsNone(actual.residual)

    def test_duplicate_rows_are_separate_identities(self):
        rows = [[1.0], [1.0], [10.0]]
        ids = ["duplicate-a", "duplicate-b", "outlier"]
        report = analyze_rows(rows, ids=ids, feature_names=["x"])
        self.assertEqual(report.ranking, ["outlier", "duplicate-a", "duplicate-b"])
        first = report.by_id()["duplicate-a"]
        second = report.by_id()["duplicate-b"]
        self.assertNotEqual(first.index, second.index)
        self.assertEqual(first.score, second.score)
        self.assertEqual(first.features[0].residual, second.features[0].residual)
        self.assertEqual(report.n_samples, 3)

    def test_zero_and_negative_weights_validation(self):
        report = analyze_rows([[1.0], [2.0]], weights=[0.0, 0.0], feature_names=["x"])
        self.assertEqual(report.n_alerts, 0)
        with self.assertRaises(ValueError):
            analyze_rows([[1.0]], weights=[-1.0], feature_names=["x"])

    def test_all_samples_remain_and_residuals_are_real(self):
        names, rows, ids, weights = random_dataset(seed=21, n=25, d=4)
        report = analyze_rows(rows, weights=weights, ids=ids, feature_names=names)
        self.assertEqual([row.uid for row in report.rows], ids)
        nonzero_residuals = 0
        for row in report.rows:
            for feature in row.features:
                if feature.residual is not None and abs(feature.residual) > 1e-12:
                    nonzero_residuals += 1
        self.assertGreater(nonzero_residuals, 50)


class IncrementalAndStateTests(unittest.TestCase):
    def test_chunked_updates_match_one_shot_report(self):
        names, rows, ids, weights = random_dataset(seed=31, n=40, d=6)
        one_shot = analyze_rows(
            rows, weights=weights, ids=ids, feature_names=names, threshold=3.2
        )
        detector = LeaveOneOutResidualDetector(feature_names=names, threshold=3.2)
        boundaries = [0, 1, 4, 11, 23, len(rows)]
        for start, end in zip(boundaries, boundaries[1:]):
            detector.update_many(
                rows[start:end],
                weights=weights[start:end],
                ids=ids[start:end],
            )
        incremental = detector.evaluate(rows, weights=weights, ids=ids)
        one_by_id = one_shot.by_id()
        inc_by_id = incremental.by_id()
        self.assertEqual(set(one_by_id), set(inc_by_id))
        for uid in ids:
            self.assertTrue(
                close(one_by_id[uid].score, inc_by_id[uid].score, tolerance=1e-12),
                msg=uid,
            )
            self.assertEqual(one_by_id[uid].alert, inc_by_id[uid].alert)

    def test_update_one_by_one_matches_batch_accumulator(self):
        names = ["a", "b"]
        rows = [[float(i), float(i % 3)] for i in range(30)]
        detector = LeaveOneOutResidualDetector(feature_names=names)
        for row in rows:
            detector.update(row)
        report = detector.evaluate(rows)
        batch = analyze_rows(rows, feature_names=names)
        for left, right in zip(report.rows, batch.rows):
            self.assertAlmostEqual(left.score, right.score, places=12)

    def test_streaming_update_and_score_matches_prefix_recompute(self):
        names = ["a", "b"]
        rows = [[float(index), float(index % 2)] for index in range(12)]
        ids = [f"stream-{index:02d}" for index in range(len(rows))]
        detector = LeaveOneOutResidualDetector(feature_names=names, threshold=3.0)
        streamed = [
            detector.update_and_score(row, sample_id=uid)
            for row, uid in zip(rows, ids)
        ]
        for index, uid in enumerate(ids):
            prefix = analyze_rows(
                rows[: index + 1],
                ids=ids[: index + 1],
                feature_names=names,
                threshold=3.0,
            )
            expected = prefix.by_id()[uid]
            actual = streamed[index]
            self.assertEqual(actual.uid, uid)
            self.assertAlmostEqual(actual.score, expected.score, places=10)
            self.assertEqual(actual.alert, expected.alert)

    def test_state_is_o_features_and_does_not_grow_with_samples(self):
        names = [f"f{index}" for index in range(32)]
        accumulator = WeightedLOOAccumulator(names)
        rng = random.Random(4)
        for _ in range(100):
            accumulator.add_sample([rng.gauss(0, 1) for _ in range(32)])
        size_100 = accumulator.state_size_bytes()
        for _ in range(900):
            accumulator.add_sample([rng.gauss(0, 1) for _ in range(32)])
        size_1000 = accumulator.state_size_bytes()
        self.assertEqual(size_100, size_1000)
        self.assertEqual(len(accumulator.weight_sum), 32)
        self.assertEqual(len(accumulator.mean), 32)
        self.assertGreater(size_100, 100 * 32)

        large = WeightedLOOAccumulator([f"f{index}" for index in range(256)])
        for _ in range(100):
            large.add_sample([rng.gauss(0, 1) for _ in range(256)])
        self.assertGreater(large.state_size_bytes(), accumulator.state_size_bytes() * 5)

    def test_state_roundtrip(self):
        accumulator = WeightedLOOAccumulator(["a", "b"])
        accumulator.add_sample([1.0, 2.0], 1.0)
        accumulator.add_sample([3.0, 4.0], 2.0)
        restored = WeightedLOOAccumulator.from_state(accumulator.export_state())
        self.assertEqual(restored.export_state(), accumulator.export_state())
        result = restored.loo_feature(0, 3.0, 2.0, included=True)
        original = accumulator.loo_feature(0, 3.0, 2.0, included=True)
        self.assertEqual(result.residual, original.residual)

    def test_single_update_p99_is_under_5ms(self):
        features = 64
        updates = 1200
        rng = random.Random(77)
        names = [f"f{index}" for index in range(features)]
        detector = LeaveOneOutResidualDetector(feature_names=names)
        for _ in range(100):
            detector.update([rng.gauss(0, 1) for _ in range(features)])
        timings_ms: list[float] = []
        for _ in range(updates):
            row = [rng.gauss(0, 1) for _ in range(features)]
            started = time.perf_counter_ns()
            detector.update(row)
            timings_ms.append((time.perf_counter_ns() - started) / 1_000_000)
        p99 = percentile(timings_ms, 0.99)
        self.assertLess(p99, 5.0, msg=f"p99 update latency {p99:.3f} ms")


class SerializationAndCliTests(unittest.TestCase):
    def test_report_json_roundtrip_and_infinity(self):
        report = analyze_rows([[0.0], [0.0], [10.0]], ids=["a", "b", "out"], feature_names=["x"])
        text = report.to_json()
        parsed = json.loads(text)
        self.assertEqual(parsed["n_samples"], 3)
        self.assertEqual(parsed["ranking"][0], "out")
        infinity_scores = [row["score"] for row in parsed["rows"] if row["uid"] == "out"]
        self.assertTrue(math.isinf(infinity_scores[0]))

    def test_cli_check_json_and_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            json_path = directory / "data.json"
            output_path = directory / "report.json"
            json_path.write_text(
                json.dumps(
                    {
                        "feature_names": ["x", "c"],
                        "rows": [
                            {"id": "a", "values": [0.0, 1.0], "weight": 1.0},
                            {"id": "b", "values": [1.0, 1.0], "weight": 1.0},
                            {"id": "out", "values": [20.0, 1.0], "weight": 1.0},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [sys.executable, "-m", "loo_residual", "check", "-i", str(json_path), "-o", str(output_path)],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            report = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(report["ranking"][0], "out")
            self.assertIn("out", report["alert_ids"])

            csv_path = directory / "data.csv"
            csv_path.write_text(
                "id,weight,x,c\n"
                "a,1,0,1\n"
                "b,1,1,1\n"
                "out,1,20,1\n",
                encoding="utf-8",
            )
            csv_output = directory / "csv-report.json"
            completed_csv = subprocess.run(
                [sys.executable, "-m", "loo_residual", "check", "-i", str(csv_path), "-o", str(csv_output)],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed_csv.returncode, 0, completed_csv.stderr)
            csv_report = json.loads(csv_output.read_text(encoding="utf-8"))
            self.assertEqual(csv_report["feature_names"], ["x", "c"])
            self.assertEqual(csv_report["ranking"][0], "out")


if __name__ == "__main__":
    unittest.main(verbosity=2)
