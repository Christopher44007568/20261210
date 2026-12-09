import unittest

from packed_sequences.benchmark import (
    INDEX_OVERHEAD_GATE,
    PACKED_PADDING_GATE,
    SPEEDUP_GATE,
    run_benchmark,
)


class PerformanceGateTests(unittest.TestCase):
    def test_default_profile_meets_all_contract_gates(self):
        report = run_benchmark(
            repeats_per_length=120,
            warmup_iterations=8,
            measured_iterations=24,
            threads=8,
        )
        self.assertLess(report.packed_padding_ratio, PACKED_PADDING_GATE)
        self.assertLessEqual(report.index_overhead_ratio, INDEX_OVERHEAD_GATE)
        self.assertGreaterEqual(report.speedup_median, SPEEDUP_GATE)
        self.assertTrue(report.passed, report.render())

    def test_contiguous_profile_runs_and_accounts_resources(self):
        report = run_benchmark(
            repeats_per_length=12,
            length_profile=tuple(range(1, 25)),
            warmup_iterations=2,
            measured_iterations=4,
            threads=8,
        )
        self.assertEqual(report.packed_padding_tokens, 0)
        self.assertLess(report.index_overhead_ratio, INDEX_OVERHEAD_GATE)
        self.assertGreater(report.valid_tokens, 0)


if __name__ == "__main__":
    unittest.main()
