"""Unit tests for the 80-digit Decimal reference oracle."""

import math
import os
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reference  # noqa: E402


class TestDecimalBetaOracle(unittest.TestCase):
    def assertClose(self, actual: D, expected: float, tol: float = 1e-20):
        self.assertLess(abs(float(actual) - expected), tol, f"{actual} vs {expected}")

    def assertDecimalClose(self, actual: D, expected: D, tol: str = "1e-30"):
        self.assertLess(abs(actual - expected), D(tol), f"{actual} vs {expected}")

    def test_uniform_prior_quantiles(self):
        self.assertClose(reference.beta_quantile(D("0.025"), D(1), D(1)), 0.025)
        self.assertClose(reference.beta_quantile(D("0.975"), D(1), D(1)), 0.975)

    def test_beta_two_one_closed_form(self):
        # Beta(2,1) CDF = x^2.
        self.assertDecimalClose(
            reference.beta_quantile(D("0.025"), D(2), D(1)), D("0.025").sqrt()
        )
        self.assertDecimalClose(
            reference.beta_quantile(D("0.975"), D(2), D(1)), D("0.975").sqrt()
        )

    def test_beta_one_two_closed_form(self):
        # Beta(1,2) CDF = 1-(1-x)^2.
        self.assertDecimalClose(
            reference.beta_quantile(D("0.025"), D(1), D(2)), D(1) - D("0.975").sqrt()
        )
        self.assertDecimalClose(
            reference.beta_quantile(D("0.975"), D(1), D(2)), D(1) - D("0.025").sqrt()
        )

    def test_arcsine_closed_form(self):
        # Beta(0.5,0.5) quantile = sin^2(p*pi/2).
        for p in (D("0.01"), D("0.025"), D("0.5"), D("0.975")):
            q = reference.beta_quantile(p, D("0.5"), D("0.5"))
            expected = math.sin(float(p) * math.pi / 2) ** 2
            # The math anchor is f64 and loses a little precision near the
            # small values; the Decimal oracle is the more accurate side.
            self.assertClose(q, expected, tol=1e-15)

    def test_extreme_weight_tail(self):
        # Beta(1, 1+1e18): lower 2.5% quantile ~ 0.0253178/1e18.
        q = reference.beta_quantile(D("0.025"), D(1), D("1000000000000000001"))
        self.assertGreater(float(q), 0.0)
        self.assertLess(float(q), 1e-15)
        self.assertAlmostEqual(float(q) * 1e18, 0.025_317_769_260_583_67, delta=1e-6)

    def test_cdf_quantile_round_trip(self):
        for a, b in ((D("0.5"), D("0.5")), (D(2), D(5)), (D(10), D(3)), (D(100), D(100))):
            for p in (D("0.01"), D("0.025"), D("0.5"), D("0.975"), D("0.99")):
                q = reference.beta_quantile(p, a, b)
                back = reference.beta_cdf(q, a, b)
                # The Decimal kernel is ~1e-15 accurate here; the acceptance
                # differential gate against Rust is 1e-9 relative.
                self.assertLess(abs(back - p), D("1e-14"), f"a={a} b={b} p={p}")

    def test_pipeline_dedup_first_wins(self):
        records = [
            ("e1", True, 1),
            ("e1", False, 99),  # duplicate, conflicting payload ignored
            ("e2", False, 2.5),
            ("e2", False, 2.5),
        ]
        result = reference.evaluate(records)
        self.assertEqual(result["records_seen"], 4)
        self.assertEqual(result["duplicate_records"], 2)
        self.assertEqual(result["unique_events"], 2)
        self.assertEqual(result["success_events"], 1)
        self.assertEqual(result["failure_events"], 1)
        self.assertEqual(result["weighted_success"], D(1))
        self.assertEqual(result["weighted_failure"], D("2.5"))
        self.assertEqual(result["alpha"], D(2))
        self.assertEqual(result["beta"], D("3.5"))

    def test_empty_pipeline_is_uniform_prior(self):
        result = reference.evaluate([])
        self.assertEqual(result["unique_events"], 0)
        self.assertEqual(result["alpha"], D(1))
        self.assertEqual(result["beta"], D(1))
        self.assertEqual(result["posterior_mean"], D("0.5"))
        self.assertEqual(result["lower"], D("0.025"))
        self.assertEqual(result["upper"], D("0.975"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
