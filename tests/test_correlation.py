import math
import unittest

from stream_autocorrelation import (
    StreamingAutocorrelator,
    StreamingPeriodEstimator,
    batch_autocorrelation,
    batch_estimate,
    correlation_curve,
)
from stream_autocorrelation.engine import normalize_batch
from stream_autocorrelation.scenarios import sine_values


class CorrelationTests(unittest.TestCase):
    def test_sine_recovers_exact_integer_period(self):
        values = sine_values(2048, period=32, noise=0.01, seed=7)
        result = batch_estimate(values, max_lag=128)
        self.assertEqual(result.lag, 32)
        self.assertAlmostEqual(result.period, 32.0, delta=0.02)
        self.assertGreater(result.correlation, 0.99)
        self.assertEqual(result.confidence, "high")
        self.assertTrue(result.confirmed)

    def test_native_and_python_curves_agree(self):
        values = [
            math.sin(i / 5.0) + 0.03 * math.sin(i * 1.7)
            if i % 89 != 0
            else None
            for i in range(700)
        ]
        numeric, observed = normalize_batch(values)
        native_curve, native_counts, native_backend = correlation_curve(
            numeric, observed, 96, backend="native"
        )
        python_curve, python_counts, python_backend = correlation_curve(
            numeric, observed, 96, backend="python"
        )
        self.assertIn("ctypes", native_backend)
        self.assertEqual(python_backend, "python")
        self.assertEqual(native_counts, python_counts)
        for native_value, python_value in zip(native_curve, python_curve):
            if math.isfinite(native_value) and math.isfinite(python_value):
                self.assertAlmostEqual(native_value, python_value, delta=1e-10)

    def test_missing_and_nan_are_masked_not_zero(self):
        values = []
        for i in range(200):
            if i in (10, 11, 12, 100):
                values.append(None if i != 100 else math.nan)
            else:
                values.append(math.sin(2 * math.pi * i / 20))
        curve, counts, _ = batch_autocorrelation(values, max_lag=20)
        self.assertEqual(counts[0], 193)  # four edges around the missing block plus two at index 100
        self.assertEqual(counts[1], 191)  # seven unique lag-2 edges touch a missing slot
        self.assertAlmostEqual(curve[19], 1.0, delta=1e-12)

    def test_constant_stream_is_unknown_and_finite(self):
        result = batch_estimate([2.5] * 1024, max_lag=128)
        self.assertIsNone(result.lag)
        self.assertIsNone(result.period)
        self.assertEqual(result.confidence, "unknown")
        self.assertEqual(result.status, "insufficient")
        payload = result.to_dict()
        json_text = __import__("json").dumps(payload, allow_nan=False)
        self.assertIn("confidence_status", json_text)

    def test_ring_window_matches_batch_curve(self):
        values = sine_values(1024, period=16, noise=0.0, seed=9)
        batch_curve, batch_counts, _ = batch_autocorrelation(values, max_lag=64)
        stream = StreamingAutocorrelator(window_size=2048, max_lag=64)
        stream.feed(values)
        ring_curve, ring_counts, _ = stream.curve()
        self.assertEqual(ring_counts, batch_counts)
        for left, right in zip(ring_curve, batch_curve):
            self.assertAlmostEqual(left, right, delta=1e-14)

    def test_invalid_arguments_and_non_finite(self):
        with self.assertRaises(ValueError):
            StreamingAutocorrelator(window_size=8, max_lag=8)
        with self.assertRaises(ValueError):
            StreamingPeriodEstimator(window_size=4, max_lag=4)
        estimator = StreamingAutocorrelator()
        with self.assertRaises(ValueError):
            estimator.update(float("inf"))

if __name__ == "__main__":
    unittest.main()
