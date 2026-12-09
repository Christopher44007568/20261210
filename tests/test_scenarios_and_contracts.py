import math
import unittest

from stream_autocorrelation import StreamingPeriodEstimator
from stream_autocorrelation.acceptance import run_acceptance
from stream_autocorrelation.scenarios import (
    amplitude_change_values,
    standard_scenarios,
)


class ScenarioContractTests(unittest.TestCase):
    def test_standard_scenarios_meet_expected_period_and_confidence(self):
        for scenario in standard_scenarios():
            with self.subTest(scenario=scenario.name):
                estimator = StreamingPeriodEstimator(window_size=8192, max_lag=512)
                estimator.feed(scenario.values)
                result = estimator.estimate()
                if scenario.require_detection:
                    self.assertIsNotNone(result.lag)
                    self.assertLessEqual(
                        abs(result.lag - scenario.expected_period), 1
                    )
                    rank = {"unknown": 0, "low": 1, "medium": 2, "high": 3}
                    self.assertGreaterEqual(
                        rank[result.confidence], rank[scenario.min_confidence]
                    )
                else:
                    self.assertIsNone(result.lag)
                    self.assertEqual(result.confidence, "unknown")

    def test_confirmed_peak_survives_amplitude_step(self):
        values = amplitude_change_values(
            n=4096,
            period=24,
            first_amplitude=1.0,
            second_amplitude=0.02,
            change_at=0.45,
            noise=0.015,
            seed=777,
        )
        estimator = StreamingPeriodEstimator(window_size=8192, max_lag=256)
        first_committed_at = None
        for start in range(0, len(values), 64):
            estimator.feed(values[start : start + 64])
            result = estimator.estimate()
            if estimator.committed_peak is not None and first_committed_at is None:
                first_committed_at = start + 64
                self.assertEqual(estimator.committed_peak.lag, 24)
        self.assertIsNotNone(first_committed_at)
        self.assertLess(first_committed_at, int(4096 * 0.45))
        final = estimator.estimate()
        self.assertEqual(estimator.committed_peak.lag, 24)
        self.assertEqual(final.lag, 24)
        self.assertTrue(final.confirmed)
        self.assertIn(final.confidence, ("medium", "high"))

    def test_acceptance_report_passes_all_contracts(self):
        report = run_acceptance()
        self.assertTrue(report["all_ok"], msg=report)
        self.assertTrue(report["memory"]["fixed_memory_ok"])
        self.assertEqual(len(report["checks"]), len(standard_scenarios()))


if __name__ == "__main__":
    unittest.main()
