import unittest

from paged_kv_service.acceptance import run_fragmentation_check


class FragmentationTests(unittest.TestCase):
    def test_reclamation_and_compaction_contract(self) -> None:
        result = run_fragmentation_check()
        self.assertTrue(result.passed, result.failures)
        self.assertEqual(result.details["target_logit_max_diff"], 0.0)
        self.assertTrue(result.details["payload_checksums_preserved"])
        self.assertTrue(result.details["live_pages_preserved"])
        self.assertEqual(
            result.details["recycled_delta"], result.details["freed_by_departures"]
        )
        self.assertGreater(result.details["recycled_delta"], 0)


if __name__ == "__main__":
    unittest.main()
