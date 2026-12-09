import unittest

from paged_kv_service import KVConfig
from paged_kv_service.pages import PagePool


class PageManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = KVConfig(page_tokens=4, kv_heads=1, head_dim=2, vocab_size=16)
        self.pool = PagePool(self.config)

    def test_allocate_release_reuse_invalidates_generation_and_clears_payload(self) -> None:
        page = self.pool.allocate("sequence-a")
        page_id = page.page_id
        generation = page.generation
        page.write_token(0, [1.0, 2.0], [3.0, 4.0])
        page.write_token(1, [5.0, 6.0], [7.0, 8.0])

        remaining = self.pool.release(page_id, "sequence-a")
        self.assertEqual(remaining, 0)
        self.assertEqual(self.pool.live_page_count, 0)
        self.assertEqual(self.pool.free_ids, [page_id])
        self.assertTrue(all(value == 0.0 for value in page.k))
        self.assertTrue(all(value == 0.0 for value in page.v))

        reused = self.pool.allocate("sequence-b")
        self.assertEqual(reused.page_id, page_id)
        self.assertGreater(reused.generation, generation)
        self.assertEqual(reused.valid_tokens, 0)
        self.assertEqual(reused.owners, {"sequence-b"})

    def test_reference_count_keeps_shared_page_alive_until_all_owners_release(self) -> None:
        page = self.pool.allocate("sequence-a")
        self.pool.acquire(page, "prefix-registry")
        self.assertEqual(page.refcount, 2)
        self.assertEqual(self.pool.live_page_count, 1)

        self.pool.release(page.page_id, "sequence-a")
        self.assertEqual(page.refcount, 1)
        self.assertEqual(self.pool.live_page_count, 1)
        self.assertNotIn(page.page_id, self.pool.free_ids)

        self.pool.release(page.page_id, "prefix-registry")
        self.assertEqual(page.refcount, 0)
        self.assertEqual(self.pool.live_page_count, 0)
        self.assertEqual(self.pool.free_ids, [page.page_id])

    def test_compact_address_space_reorders_pages_and_returns_id_map(self) -> None:
        first = self.pool.allocate("a")
        middle = self.pool.allocate("b")
        last = self.pool.allocate("c")
        self.pool.release(middle.page_id, "b")

        mapping = self.pool.compact_address_space()
        self.assertEqual(mapping, {0: 0, 2: 1, 1: 2})
        self.assertIs(self.pool.pages[0], first)
        self.assertIs(self.pool.pages[1], last)
        self.assertIs(self.pool.pages[2], middle)
        self.assertEqual(first.page_id, 0)
        self.assertEqual(last.page_id, 1)
        self.assertEqual(middle.page_id, 2)
        self.assertEqual(self.pool.free_ids, [2])

    def test_invalid_configuration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            KVConfig(page_tokens=0)
        with self.assertRaises(ValueError):
            KVConfig(head_dim=0)
        with self.assertRaises(ValueError):
            KVConfig(eos_token=999, vocab_size=16)


if __name__ == "__main__":
    unittest.main()
