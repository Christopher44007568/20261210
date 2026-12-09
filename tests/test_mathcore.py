import math
import unittest

from infostat.mathcore import (
    base_divisor,
    conditional_breakdown,
    entropy_from_counts,
    log_ratio,
)


class TestLogRatio(unittest.TestCase):
    def test_equal_counts_is_exact_zero(self):
        self.assertEqual(log_ratio(123456, 123456), 0.0)
        self.assertEqual(log_ratio(1, 1), 0.0)

    def test_matches_math_log_far_ratio(self):
        self.assertAlmostEqual(log_ratio(1, 10**12), -math.log(10**12), places=12)
        self.assertAlmostEqual(log_ratio(37, 1000), math.log(37 / 1000), places=14)

    def test_near_equal_keeps_small_log_ratio(self):
        n = 10**18
        ratio = log_ratio(n - 1, n)
        # Naive math.log((n-1)/n) rounds the ratio to exactly 1.0; the
        # log1p path must preserve the ~1e-18 term.
        self.assertAlmostEqual(ratio, -1e-18, delta=1e-22)
        self.assertLess(ratio, 0.0)

    def test_symmetric_close_above_one(self):
        self.assertAlmostEqual(log_ratio(n := 10**18 + 1, 10**18), 1e-18, delta=1e-22)

    def test_huge_counts_do_not_overflow(self):
        big = 10**400
        value = log_ratio(1, big)
        self.assertTrue(math.isfinite(value))
        self.assertAlmostEqual(value, -math.log(10) * 400, places=10)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            log_ratio(0, 10)
        with self.assertRaises(ValueError):
            log_ratio(1, 0)


class TestEntropy(unittest.TestCase):
    def test_uniform_distribution(self):
        for categories in (1, 2, 3, 10, 1000):
            counts = [7] * categories
            with self.subTest(categories=categories):
                self.assertAlmostEqual(
                    entropy_from_counts(counts), math.log(categories), places=12
                )

    def test_constant_is_zero(self):
        self.assertEqual(entropy_from_counts({"only": 10**12}), 0.0)

    def test_two_point_fifty_fifty(self):
        self.assertAlmostEqual(entropy_from_counts({"a": 1, "b": 1}), math.log(2), places=14)

    def test_zero_entries_contribute_nothing(self):
        self.assertAlmostEqual(
            entropy_from_counts({"a": 0, "b": 1, "c": 1, "d": 0}),
            math.log(2),
            places=14,
        )

    def test_empty_is_zero_not_nan(self):
        self.assertEqual(entropy_from_counts({}), 0.0)
        self.assertEqual(entropy_from_counts([], total=0), 0.0)

    def test_base_conversion(self):
        divisor_bits = base_divisor("bit")
        self.assertAlmostEqual(divisor_bits, math.log(2), places=16)
        bits = entropy_from_counts([1, 1], divisor=divisor_bits)
        self.assertAlmostEqual(bits, 1.0, places=14)
        self.assertAlmostEqual(entropy_from_counts([1, 1], divisor=base_divisor("log10")),
                                math.log10(2), places=14)
        with self.assertRaises(ValueError):
            base_divisor("bogus-base")
        with self.assertRaises(ValueError):
            base_divisor(1)


class TestConditionalBreakdown(unittest.TestCase):
    def test_rows_sum_to_conditional_entropy(self):
        joint = {("a", "x"): 4, ("a", "y"): 1, ("b", "x"): 2, ("b", "y"): 3}
        marginal_y = {"x": 6, "y": 4}
        rows = conditional_breakdown(joint, marginal_y, "y")
        self.assertEqual({row["label"] for row in rows}, {"x", "y"})
        total_contribution = math.fsum(float(row["contribution"]) for row in rows)
        # H(X|Y) computed directly.
        expected = 0.0
        for (x, y), n in joint.items():
            ny = marginal_y[y]
            expected += (n / 10) * (-log_ratio(n, ny))
        self.assertAlmostEqual(total_contribution, expected, places=14)
        for row in rows:
            self.assertTrue(math.isfinite(float(row["conditional_entropy"])))
            self.assertGreaterEqual(float(row["conditional_entropy"]), 0.0)
            self.assertLessEqual(
                float(row["conditional_entropy"]),
                math.log(int(row["distinct_values"])) + 1e-12,
            )

    def test_invalid_given(self):
        with self.assertRaises(ValueError):
            conditional_breakdown({("a", "x"): 1}, {"x": 1}, "z")


if __name__ == "__main__":
    unittest.main()
