import unittest

from permutation_tester import QuantileError, quantile, quantile_95
from permutation_tester.interval import (
    clopper_pearson_interval,
    normal_ppf,
    regularized_beta_cdf,
    wilson_interval,
)


class QuantileTests(unittest.TestCase):
    def test_linear_matches_numpy_style_position(self) -> None:
        values = list(range(100))
        self.assertAlmostEqual(quantile(values, 0.95), 94.05, places=12)
        self.assertEqual(quantile_95(values), 94.05)
        self.assertEqual(quantile(values, 0.0), 0)
        self.assertEqual(quantile(values, 1.0), 99)

    def test_methods_and_small_samples(self) -> None:
        values = [3, 1, 2]
        self.assertEqual(quantile(values, 0.5), 2)
        self.assertEqual(quantile(values, 0.9, method="lower"), 2)
        self.assertEqual(quantile(values, 0.9, method="higher"), 3)
        self.assertEqual(quantile(values, 0.9, method="nearest"), 3)
        self.assertEqual(quantile(values, 0.9, method="midpoint"), 2.5)

    def test_does_not_mutate_default_input(self) -> None:
        values = [3, 1, 2]
        self.assertEqual(quantile(values, 0.5), 2)
        self.assertEqual(values, [3, 1, 2])

    def test_empty_and_bad_q(self) -> None:
        with self.assertRaises(QuantileError):
            quantile([], 0.95)
        with self.assertRaises(QuantileError):
            quantile([1, 2], 1.1)
        with self.assertRaises(QuantileError):
            quantile(["a", "b"], 0.5)
        with self.assertRaises(QuantileError):
            quantile([1.0, float("nan"), 2.0], 0.5)

    def test_wilson_interval_and_normal_ppf(self) -> None:
        self.assertAlmostEqual(normal_ppf(0.975), 1.9599639845, places=8)
        interval = wilson_interval(0, 200, 0.95)
        self.assertTrue(interval.approximate)
        self.assertEqual((interval.lower, interval.upper), (0.0, interval.upper))
        self.assertLess(interval.upper, 0.02)
        with self.assertRaises(ValueError):
            wilson_interval(3, 2)

    def test_clopper_pearson_endpoints_invert_beta_cdf(self) -> None:
        interval = clopper_pearson_interval(6, 100, 0.95)
        self.assertFalse(interval.approximate)
        self.assertEqual(interval.method, "clopper_pearson")
        self.assertAlmostEqual(regularized_beta_cdf(interval.lower, 6, 95), 0.025, places=10)
        self.assertAlmostEqual(regularized_beta_cdf(interval.upper, 7, 94), 0.975, places=10)

        zero = clopper_pearson_interval(0, 200, 0.95)
        self.assertEqual(zero.lower, 0.0)
        self.assertAlmostEqual(zero.upper, 1.0 - 0.025 ** (1 / 200), places=12)


if __name__ == "__main__":
    unittest.main()
