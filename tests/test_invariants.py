import math
import unittest

from stream_autocorrelation import StreamingPeriodEstimator, batch_estimate
from stream_autocorrelation.scenarios import (
    amplitude_change_values,
    missing_values,
    trend_values,
    tiny_amplitude_values,
)


class InvariantTests(unittest.TestCase):
    def assert_estimate_matches(self, left, right, *, correlation_tol=1e-10):
        self.assertEqual(left.lag, right.lag)
        self.assertEqual(left.confidence, right.confidence)
        self.assertEqual(left.status, right.status)
        if left.correlation is None:
            self.assertIsNone(right.correlation)
        else:
            self.assertAlmostEqual(
                left.correlation, right.correlation, delta=correlation_tol
            )

    def test_proportional_scale_and_translation_are_invariant(self):
        base = trend_values(3000, period=36, trend_slope=0.002, seed=201)
        reference = batch_estimate(base, max_lag=256)
        self.assertEqual(reference.lag, 36)
        for scale in (1e-12, 1e-6, 0.25, 2.0, 1e6, 1e12, -7.0):
            scaled = [value * scale for value in base]
            result = batch_estimate(scaled, max_lag=256)
            self.assert_estimate_matches(
                reference, result, correlation_tol=1e-8
            )
        translated = [value + 1_000_000.0 for value in base]
        translated_result = batch_estimate(translated, max_lag=256)
        self.assertEqual(translated_result.lag, reference.lag)
        self.assertEqual(translated_result.confidence, reference.confidence)

    def test_tiny_amplitude_scale_does_not_change_result(self):
        base = tiny_amplitude_values(3000, period=22, amplitude=1e-10, noise=1e-12)
        reference = batch_estimate(base, max_lag=128)
        self.assertEqual(reference.lag, 22)
        scaled = [value * 1e12 for value in base]
        result = batch_estimate(scaled, max_lag=128)
        self.assert_estimate_matches(reference, result, correlation_tol=1e-8)

    def test_arbitrary_chunk_boundaries_match_whole_batch(self):
        values = missing_values(3200, period=27, missing_rate=0.08, seed=303)
        reference = batch_estimate(values, max_lag=256)
        for chunk_size in (1, 2, 3, 7, 13, 37, 64, 128, 1000):
            estimator = StreamingPeriodEstimator(window_size=8192, max_lag=256)
            for start in range(0, len(values), chunk_size):
                estimator.feed(values[start : start + chunk_size])
            streamed = estimator.estimate()
            self.assert_estimate_matches(
                reference, streamed, correlation_tol=1e-12
            )
            self.assertTrue(streamed.confirmed)

    def test_separate_chunks_fed_to_one_stream_are_order_independent_of_boundary(self):
        values = amplitude_change_values(3600, period=24, seed=404)
        whole = batch_estimate(values, max_lag=256)
        first_boundary = StreamingPeriodEstimator(window_size=8192, max_lag=256)
        second_boundary = StreamingPeriodEstimator(window_size=8192, max_lag=256)
        cuts = (1000, 2000, 2600)
        start = 0
        for cut in cuts:
            first_boundary.feed(values[start:cut])
            start = cut
        first_boundary.feed(values[start:])
        for chunk in (values[:137], values[137:2500], values[2500:]):
            second_boundary.feed(chunk)
        self.assert_estimate_matches(whole, first_boundary.estimate())
        self.assert_estimate_matches(whole, second_boundary.estimate())

    def test_json_report_is_serializable(self):
        result = batch_estimate(
            [math.sin(2 * math.pi * i / 18) for i in range(1200)],
            max_lag=96,
        )
        import json

        payload = result.to_dict()
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        self.assertIn('"lag": 18', encoded)
        self.assertIn("peaks", encoded)


if __name__ == "__main__":
    unittest.main()
