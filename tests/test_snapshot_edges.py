import json
import math
import subprocess
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from infostat import MISSING, InformationStats, merge_shards

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSnapshotImmutability(unittest.TestCase):
    def test_published_snapshot_survives_later_updates_and_new_categories(self):
        stats = InformationStats()
        stats.update("a", "x")
        first = stats.snapshot()
        first_report = first.report().as_dict()

        stats.update("a", "x", 100)
        stats.update("brand-new", "brand-new-y")
        stats.update("another", "pair")
        second = stats.snapshot()

        self.assertEqual(first.report().as_dict(), first_report)
        self.assertEqual(first.report().distinct_pairs, 1)
        self.assertEqual(len(first.joint), 1)
        self.assertNotEqual(second.report().distinct_pairs, first.report().distinct_pairs)
        # The live collector changed; the published snapshot did not.
        self.assertEqual(stats.category_count(), 3)

    def test_snapshot_mappings_are_read_only(self):
        stats = InformationStats()
        stats.update("a", "x")
        snapshot = stats.snapshot()
        with self.assertRaises(TypeError):
            snapshot.joint[("b", "y")] = 1
        with self.assertRaises(TypeError):
            snapshot.marginal_x["b"] = 1

    def test_report_dataclass_is_frozen(self):
        report = InformationStats().snapshot().report()
        with self.assertRaises(FrozenInstanceError):
            report.mutual_information = 1.0

    def test_snapshot_merge_creates_independent_view(self):
        left = InformationStats(); left.update("a", "x", 2)
        right = InformationStats(); right.update("b", "y", 3)
        merged = merge_shards([left.snapshot(), right.snapshot()])
        snapshot = merged.snapshot()
        merged.update("c", "z")
        self.assertEqual(snapshot.report().distinct_pairs, 2)


class TestMissingAndZeroHandling(unittest.TestCase):
    def test_none_and_nan_excluded_by_default(self):
        stats = InformationStats()
        stats.update("a", "x")
        stats.update(None, "y")
        stats.update("b", None)
        stats.update(float("nan"), "z")
        stats.update(None, None)
        report = stats.report()
        self.assertEqual(report.total, 1)
        self.assertEqual(report.missing_total, 4)
        self.assertEqual(report.missing_x, 3)  # None, NaN, None
        self.assertEqual(report.missing_y, 2)  # ("b", None), (None, None)
        self.assertEqual(report.missing_both, 1)
        self.assertEqual(report.distinct_pairs, 1)

    def test_configured_missing_values(self):
        stats = InformationStats(missing_values=("", "NA"))
        stats.update("", "x")
        stats.update("NA", "y")
        stats.update("ok", "x")
        report = stats.report()
        self.assertEqual(report.total, 1)
        self.assertEqual(report.missing_total, 2)

    def test_category_policy_includes_missing_as_sentinel(self):
        stats = InformationStats(missing_policy="category")
        stats.update("a", "x")
        stats.update(None, "y")
        stats.update("b", None)
        stats.update(None, None)
        snapshot = stats.snapshot()
        report = snapshot.report()
        self.assertEqual(report.total, 4)
        self.assertEqual(report.distinct_pairs, 4)
        self.assertIn(MISSING, snapshot.marginal_x)
        self.assertIn(MISSING, snapshot.marginal_y)
        rows = snapshot.conditional_breakdown("y")
        self.assertTrue(all(math.isfinite(row["conditional_entropy"]) for row in rows))

    def test_empty_state_is_all_zero_and_json_safe(self):
        report = InformationStats().report()
        data = report.as_dict()
        for key, value in data.items():
            if isinstance(value, float):
                self.assertEqual(value, 0.0)
                self.assertTrue(math.isfinite(value))
        encoded = report.to_json()
        parsed = json.loads(encoded)
        self.assertEqual(parsed["total"], 0)
        self.assertNotIn("NaN", encoded)

    def test_invalid_counts_and_base(self):
        stats = InformationStats()
        with self.assertRaises(ValueError):
            stats.update("a", "x", count=0)
        with self.assertRaises(ValueError):
            stats.update("a", "x", count=-3)
        with self.assertRaises(TypeError):
            stats.update("a", "x", count=1.5)
        with self.assertRaises(ValueError):
            InformationStats(base="not-a-base")
        with self.assertRaises(TypeError):
            stats.update(["unhashable"], "x")


class TestOverflowSafetyAndBounds(unittest.TestCase):
    def test_astronomical_counts_remain_finite(self):
        stats = InformationStats()
        stats.update("dominant", "d", 10**100)
        stats.update("rare", "r", 1)
        stats.update("rare", "d", 10**90)
        report = stats.report()
        for field in (
            "entropy_x",
            "entropy_y",
            "entropy_joint",
            "mutual_information",
            "conditional_entropy_x_given_y",
            "conditional_entropy_y_given_x",
        ):
            value = getattr(report, field)
            self.assertTrue(math.isfinite(value), f"{field}={value}")
            self.assertGreaterEqual(value, -1e-12)
        encoded = report.to_json()
        self.assertNotIn("NaN", encoded)
        self.assertNotIn("Infinity", encoded)

    def test_conditional_terms_within_bounds(self):
        import random

        rng = random.Random(77)
        stats = InformationStats()
        for _ in range(5000):
            stats.update(rng.randrange(8), rng.randrange(13), rng.randrange(1, 6))
        snapshot = stats.snapshot()
        for given, condition_map, global_field in (
            ("y", snapshot.marginal_y, "conditional_entropy_x_given_y"),
            ("x", snapshot.marginal_x, "conditional_entropy_y_given_x"),
        ):
            rows = snapshot.conditional_breakdown(given)
            summed = math.fsum(float(row["contribution"]) for row in rows)
            self.assertAlmostEqual(summed, getattr(snapshot.report(), global_field), places=12)
            for row in rows:
                entropy = float(row["conditional_entropy"])
                alternatives = int(row["distinct_values"])
                self.assertTrue(math.isfinite(entropy))
                self.assertGreaterEqual(entropy, -1e-12)
                self.assertLessEqual(entropy, math.log(alternatives) + 1e-12)

    def test_report_json_is_parseable_and_complete(self):
        stats = InformationStats(base="2")
        stats.update("a", "x", 2)
        stats.update("b", "y", 1)
        parsed = json.loads(stats.report().to_json())
        self.assertEqual(parsed["base"], "2")
        self.assertGreater(parsed["entropy_joint"], 0)
        self.assertIn("consistency_residual", parsed)


class TestCLI(unittest.TestCase):
    def test_cli_jsonl_end_to_end(self):
        payload = '{"x":"a","y":"x"}\n{"x":"a","y":"x"}\n{"x":"b","y":"y"}\n'
        result = subprocess.run(
            [sys.executable, "-m", "infostat.cli"],
            input=payload,
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["categories"]["distinct_pairs"], 2)
        expected_joint = -(
            (2 / 3) * math.log(2 / 3) + (1 / 3) * math.log(1 / 3)
        )
        self.assertAlmostEqual(report["entropy_joint"], expected_joint, places=12)

    def test_cli_tsv_and_bad_input(self):
        result = subprocess.run(
            [sys.executable, "-m", "infostat.cli", "--format", "tsv"],
            input="a\tx\nb\ty\n",
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["total"], 2)

        bad = subprocess.run(
            [sys.executable, "-m", "infostat.cli"],
            input="not-json\n",
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            timeout=60,
        )
        self.assertEqual(bad.returncode, 2)
        self.assertIn("invalid JSON", bad.stderr)


if __name__ == "__main__":
    unittest.main()
