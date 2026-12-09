import unittest

from paged_kv_service.acceptance import run_acceptance


class AcceptanceGateTests(unittest.TestCase):
    def test_full_contract_report_passes_all_thresholds(self) -> None:
        report = run_acceptance()
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.failures, [])

        equivalence = report.metrics["batch-composition-logits-equivalence"]
        prefix = report.metrics["shared-prefix-exact-hit"]
        capacity = report.metrics["capacity-efficiency-and-cache-peak"]
        latency = report.metrics["dynamic-batch-p95-latency"]

        self.assertLess(equivalence["max_abs_logit_diff"], 1e-5)
        self.assertLess(prefix["max_abs_logit_diff"], 1e-5)
        self.assertGreaterEqual(capacity["capacity_speedup"], 2.0)
        self.assertLessEqual(capacity["max_instantaneous_cache_ratio"], 1.2)
        self.assertLess(latency["batch_p95_ms"], 120.0)
        self.assertLess(latency["request_p95_ms"], 120.0)


if __name__ == "__main__":
    unittest.main()
