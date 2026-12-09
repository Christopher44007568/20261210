import random
import unittest

from paged_kv_service import KVConfig, PagedKVService
from paged_kv_service.acceptance import max_abs_difference


class RandomizedPropertyTests(unittest.TestCase):
    def test_random_page_sizes_batches_churn_and_compaction(self) -> None:
        rng = random.Random(20261210)
        global_max_diff = 0.0

        for case in range(40):
            config = KVConfig(
                page_tokens=rng.choice([1, 2, 3, 4, 8]),
                kv_heads=rng.choice([1, 2]),
                head_dim=rng.choice([2, 4, 8]),
                vocab_size=rng.choice([8, 16, 32]),
                seed=1000 + case,
                max_new_tokens=12,
                prefix_cache_pages=rng.choice([0, 1, 2, 8, 64]),
            )
            target_prompt = [
                rng.randrange(config.vocab_size) for _ in range(rng.randint(1, 45))
            ]

            reference = PagedKVService(config)
            reference.submit(target_prompt, request_id="target", max_new_tokens=12)
            step_count = rng.randint(1, 6)
            reference_trajectory = [
                reference.step(["target"]).results[0].logits for _ in range(step_count)
            ]

            service = PagedKVService(config)
            service.submit(target_prompt, request_id="target", max_new_tokens=12)
            companions = []
            for index in range(rng.randint(0, 8)):
                tokens = [
                    rng.randrange(config.vocab_size)
                    for _ in range(rng.randint(1, 40))
                ]
                request_id = f"companion-{index}"
                service.submit(tokens, request_id=request_id, max_new_tokens=12)
                companions.append(request_id)

            for step_index, expected_logits in enumerate(reference_trajectory):
                members = ["target"]
                if companions and rng.random() < 0.8:
                    member_count = rng.randint(0, min(4, len(companions)))
                    members.extend(rng.sample(companions, member_count))
                result = service.step(members)
                difference = max_abs_difference(
                    expected_logits, result.logits_by_id["target"]
                )
                global_max_diff = max(global_max_diff, difference)
                self.assertLess(difference, 1e-5, (case, step_index, config))

                if rng.random() < 0.25:
                    service.reclaim_fragments(compact=True)

                if rng.random() < 0.2 and companions:
                    departing = rng.choice(companions)
                    if departing in service.sequences:
                        service.release(departing)
                        companions.remove(departing)

            before_compaction = service.logits("target")
            service.compact_pages()
            after_compaction = service.logits("target")
            compaction_diff = max_abs_difference(before_compaction, after_compaction)
            global_max_diff = max(global_max_diff, compaction_diff)
            self.assertEqual(compaction_diff, 0.0, case)

            self.assertEqual(
                service.pool.live_page_count,
                sum(page.refcount > 0 for page in service.pool.pages),
            )
            self.assertEqual(
                len(service.pool.free_ids),
                sum(page.refcount == 0 for page in service.pool.pages),
            )
            for state in service.sequences.values():
                for mapping in state.page_table:
                    page = service.pool.pages[mapping.page_id]
                    self.assertEqual(page.generation, mapping.generation)
                    self.assertLessEqual(page.valid_tokens, page.page_tokens)

            service.release("target")
            reference.release("target")
            for request_id in list(service.sequences):
                service.release(request_id)

        self.assertEqual(global_max_diff, 0.0)


if __name__ == "__main__":
    unittest.main()
