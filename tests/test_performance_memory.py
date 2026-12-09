import unittest
import math
import time

from stream_autocorrelation import StreamingPeriodEstimator
from stream_autocorrelation.benchmark import benchmark_update
from stream_autocorrelation.scenarios import long_run_values


class PerformanceMemoryTests(unittest.TestCase):
    def test_state_memory_is_fixed_after_warmup(self):
        window_size = 1024
        max_lag = 128
        estimator = StreamingPeriodEstimator(
            window_size=window_size, max_lag=max_lag
        )
        expected_bytes = window_size * 8 + window_size
        self.assertEqual(estimator.state_bytes(), expected_bytes)
        for i in range(120_000):
            estimator.update(math.sin(2.0 * math.pi * i / 65.0))
        self.assertEqual(estimator.state_bytes(), expected_bytes)
        self.assertEqual(estimator.sample_count, 120_000)
        result = estimator.estimate()
        self.assertEqual(result.window_count, window_size)
        self.assertEqual(result.lag, 65)

    def test_update_throughput_meets_200k_records_per_second(self):
        report = benchmark_update(
            n=200_000,
            window_size=4096,
            max_lag=512,
            repeats=1,
        )
        rate = report["median_update_rate_per_second"]
        self.assertGreaterEqual(
            rate,
            200_000,
            msg=f"update throughput {rate:.0f} records/s below contract",
        )

    def test_long_running_stream_recovers_period_with_fixed_state(self):
        estimator = StreamingPeriodEstimator(window_size=4096, max_lag=512)
        start = time.perf_counter()
        for value in long_run_values(200_000, period=37, noise=0.08):
            estimator.update(value)
        elapsed = time.perf_counter() - start
        result = estimator.estimate()
        self.assertEqual(result.lag, 37)
        self.assertIn(result.confidence, ("medium", "high"))
        self.assertEqual(estimator.state_bytes(), 4096 * 8 + 4096)
        self.assertGreater(200_000 / elapsed, 200_000)

if __name__ == "__main__":
    unittest.main()
