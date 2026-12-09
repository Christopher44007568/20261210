import math
import random
import unittest

from infostat import InformationStats
from infostat.reference import compare_report_to_decimal, max_abs_error

CONTRACT_TOLERANCE = 1e-10


def feed_count_map(stats, joint_map):
    for (x, y), count in joint_map.items():
        stats.update(x, y, count)
    return stats


class TestDecimalAccuracy(unittest.TestCase):
    def assertWithinContract(self, stats, label):
        snapshot = stats.snapshot()
        ok, errors = compare_report_to_decimal(snapshot, tolerance=CONTRACT_TOLERANCE)
        worst = max(errors.values())
        self.assertTrue(ok, f"{label}: errors={ {k: f'{v:.3e}' for k, v in errors.items()} }")
        self.assertLess(worst, CONTRACT_TOLERANCE, label)
        return errors

    def test_uniform_grid(self):
        stats = InformationStats()
        for x in range(6):
            for y in range(7):
                stats.update(x, y, 100)
        errors = self.assertWithinContract(stats, "uniform-grid")
        report = stats.report()
        self.assertAlmostEqual(report.entropy_joint, math.log(42), places=12)
        self.assertAlmostEqual(report.entropy_x, math.log(6), places=12)
        self.assertAlmostEqual(report.entropy_y, math.log(7), places=12)
        self.assertAlmostEqual(report.mutual_information, 0.0, delta=1e-12)
        self.assertLess(max(errors.values()), 1e-12)

    def test_seeded_random_counts(self):
        rng = random.Random(20261210)
        joint = {}
        for _ in range(400):
            key = (rng.randrange(30), rng.randrange(40))
            joint[key] = joint.get(key, 0) + rng.randrange(1, 60)
        stats = feed_count_map(InformationStats(), joint)
        self.assertWithinContract(stats, "random-counts")

    def test_heavy_tail_many_singletons(self):
        categories = 20000
        stats = InformationStats()
        for index in range(categories):
            stats.update(index, (index * 7 + 3) % categories)
        report = stats.report()
        self.assertAlmostEqual(report.entropy_joint, math.log(categories), places=10)
        self.assertTrue(all(math.isfinite(v) for v in report.as_dict().values() if isinstance(v, float)))

    def test_heavy_tail_decimal_oracle(self):
        categories = 3000
        stats = InformationStats()
        for index in range(categories):
            stats.update(index, (index * 7 + 3) % categories)
        errors = max_abs_error(stats.snapshot())
        self.assertLess(max(errors.values()), 1e-10)

    def test_constant_joint_variants(self):
        for weight in (1, 2, 10**6, 10**12, 10**100):
            stats = InformationStats()
            stats.update("only-x", "only-y", weight)
            report = stats.report()
            for field in (
                "entropy_x",
                "entropy_y",
                "entropy_joint",
                "mutual_information",
                "conditional_entropy_x_given_y",
                "conditional_entropy_y_given_x",
                "consistency_residual",
            ):
                with self.subTest(weight=weight, field=field):
                    value = getattr(report, field)
                    self.assertTrue(math.isfinite(value))
                    self.assertEqual(value, 0.0)
            ok, errors = compare_report_to_decimal(stats.snapshot())
            self.assertTrue(ok, errors)

    def test_deterministic_perfect_correlation(self):
        for mapping in (lambda i: i, lambda i: 99 - i, lambda i: (i * 3) % 100):
            stats = InformationStats()
            for i in range(100):
                stats.update(i, mapping(i), 3)
            report = stats.report()
            self.assertAlmostEqual(report.mutual_information, math.log(100), places=12)
            self.assertAlmostEqual(report.entropy_joint, math.log(100), places=12)
            self.assertEqual(report.conditional_entropy_x_given_y, 0.0)
            self.assertEqual(report.conditional_entropy_y_given_x, 0.0)
            self.assertWithinContract(stats, "deterministic")

    def test_exact_independence_factorized_counts(self):
        nx, ny = 5, 4
        # n_xy = a_x * b_y / gcd style integer factorization via weights.
        weights_x = [2, 3, 5, 7, 11]
        weights_y = [1, 4, 9, 16]
        stats = InformationStats()
        total = sum(weights_x) * sum(weights_y)
        for ix, wx in enumerate(weights_x):
            for iy, wy in enumerate(weights_y):
                stats.update(ix, iy, wx * wy)
        report = stats.report()
        self.assertAlmostEqual(report.mutual_information, 0.0, delta=1e-12)
        self.assertAlmostEqual(
            report.conditional_entropy_x_given_y, report.entropy_x, places=12
        )
        self.assertAlmostEqual(
            report.conditional_entropy_y_given_x, report.entropy_y, places=12
        )
        self.assertWithinContract(stats, "independence")
        self.assertEqual(stats.total, total)

    def test_base_two_matches_decimal_nat_divided_by_ln2(self):
        stats = feed_count_map(
            InformationStats(base="bit"),
            {("a", "x"): 3, ("a", "y"): 1, ("b", "x"): 2, ("c", "y"): 4},
        )
        nat_stats = feed_count_map(
            InformationStats(base="nat"),
            {("a", "x"): 3, ("a", "y"): 1, ("b", "x"): 2, ("c", "y"): 4},
        )
        nat_report = nat_stats.report()
        bit_report = stats.report()
        for nat_value, bit_value in (
            (nat_report.entropy_joint, bit_report.entropy_joint),
            (nat_report.mutual_information, bit_report.mutual_information),
            (
                nat_report.conditional_entropy_x_given_y,
                bit_report.conditional_entropy_x_given_y,
            ),
        ):
            self.assertAlmostEqual(bit_value, nat_value / math.log(2), places=12)

    def test_identity_consistency_residual_tiny(self):
        rng = random.Random(4242)
        stats = InformationStats()
        for _ in range(3000):
            stats.update(rng.randrange(12), rng.randrange(18), rng.randrange(1, 5))
        report = stats.report()
        self.assertLess(report.consistency_residual, 1e-10)
        self.assertGreaterEqual(report.mutual_information, -1e-12)
        self.assertGreaterEqual(report.conditional_entropy_x_given_y, 0.0)
        self.assertGreaterEqual(report.conditional_entropy_y_given_x, 0.0)


if __name__ == "__main__":
    unittest.main()
