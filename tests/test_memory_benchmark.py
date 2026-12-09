from __future__ import annotations

import time
import unittest

from paircorr import CorrelationAccumulator
from paircorr.benchmark import make_rows, memory_sweep
from paircorr.core import pair_count


class TestMemoryContract(unittest.TestCase):
    def test_record_count_under_1_2_v_squared(self):
        for v in (1, 2, 3, 4, 8, 16, 64, 256):
            records = pair_count(v)
            self.assertLessEqual(records, 1.2 * v * v)

    def test_state_size_independent_of_row_count(self):
        small = CorrelationAccumulator(n_variables=16)
        small.update_batch(make_rows(16, 1_000, seed=1))
        large = CorrelationAccumulator(n_variables=16)
        large.update_batch(make_rows(16, 100_000, seed=1))
        self.assertEqual(small.state_bytes_compact(), large.state_bytes_compact())
        self.assertEqual(small.state_record_count(), large.state_record_count())

    def test_memory_sweep_quadratic(self):
        sweep = memory_sweep((8, 16, 32, 64))
        for item in sweep:
            self.assertLessEqual(item["record_ratio_to_v_squared"], 1.2)
        by_v = {item["variables"]: item["compact_state_bytes"] for item in sweep}
        self.assertAlmostEqual(by_v[16] / by_v[8], 4.0, delta=0.25)
        self.assertAlmostEqual(by_v[32] / by_v[16], 4.0, delta=0.25)
        self.assertAlmostEqual(by_v[64] / by_v[32], 4.0, delta=0.25)

    def test_throughput_smoke_native(self):
        rows = make_rows(8, 30_000, seed=5)
        acc = CorrelationAccumulator(n_variables=8)
        started = time.perf_counter()
        for row in rows:
            acc.update(row)
        elapsed = time.perf_counter() - started
        rate = 30_000 / elapsed
        # Loose regression floor; the formal 200k gate is in acceptance/benchmark.
        self.assertGreater(rate, 100_000, f"native update rate collapsed: {rate:.0f}/s")
        report = acc.report()
        self.assertEqual(report.total_rows, 30_000)


if __name__ == "__main__":
    unittest.main()
