import unittest

from paged_kv_service import KVConfig, PagedKVService, UnknownRequestError
from paged_kv_service.acceptance import (
    LOGIT_TOLERANCE,
    max_abs_difference,
    run_lifecycle_safety_check,
    run_prefix_sharing_check,
)


class PrefixSharingTests(unittest.TestCase):
    def test_prefix_acceptance_contract(self) -> None:
        result = run_prefix_sharing_check()
        self.assertTrue(result.passed, result.failures)
        self.assertEqual(result.details["max_abs_logit_diff"], 0.0)
        self.assertTrue(result.details["payload_identical"])

    def test_shared_prefix_survives_departure_and_remains_exact(self) -> None:
        config = KVConfig(
            page_tokens=4,
            kv_heads=1,
            head_dim=8,
            vocab_size=32,
            seed=24680,
            max_new_tokens=0,
        )
        prefix = [1, 2, 3, 4]
        service = PagedKVService(config)
        service.submit(prefix + [5], request_id="first", max_new_tokens=0)

        release = service.release("first")
        self.assertEqual(release.freed_pages, 1)
        self.assertEqual(release.retained_shared_pages, 1)
        self.assertEqual(service.pool.live_page_count, 1)

        second = service.submit(prefix + [6], request_id="second", max_new_tokens=0)
        self.assertEqual(second.matched_prefix_blocks, 1)
        self.assertEqual(service.sequences["second"].page_table[0].page_id, 0)

        reference = PagedKVService(config, enable_prefix_sharing=False)
        reference.submit(prefix + [6], request_id="reference", max_new_tokens=0)
        difference = max_abs_difference(
            service.logits("second"), reference.logits("reference")
        )
        self.assertLess(difference, LOGIT_TOLERANCE)

    def test_prefix_cache_eviction_never_releases_active_page(self) -> None:
        config = KVConfig(
            page_tokens=4,
            kv_heads=1,
            head_dim=4,
            vocab_size=16,
            prefix_cache_pages=1,
        )
        service = PagedKVService(config)
        service.submit([1, 2, 3, 4], request_id="active", max_new_tokens=0)

        evicted = service.evict_prefix_cache(max_entries=0)
        self.assertEqual(len(evicted), 1)
        state = service.sequences["active"]
        page = service.pool.pages[state.page_table[0].page_id]
        self.assertEqual(page.refcount, 1)
        self.assertEqual(service.pool.live_page_count, 1)

        report = service.release("active")
        self.assertEqual(report.freed_pages, 1)
        self.assertEqual(service.pool.live_page_count, 0)


class LifecycleSafetyTests(unittest.TestCase):
    def test_departure_recycling_acceptance_contract(self) -> None:
        result = run_lifecycle_safety_check()
        self.assertTrue(result.passed, result.failures)
        self.assertEqual(result.details["incoming_max_diff"], 0.0)
        self.assertTrue(result.details["boundary_ignores_stale_slots"])

    def test_release_unknown_request_raises(self) -> None:
        service = PagedKVService(KVConfig())
        with self.assertRaises(UnknownRequestError):
            service.release("missing")


if __name__ == "__main__":
    unittest.main()
