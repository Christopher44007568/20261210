import unittest

from paged_kv_service.acceptance import (
    LOGIT_TOLERANCE,
    max_abs_difference,
    run_batch_equivalence_check,
)
from paged_kv_service import KVConfig, PagedKVService


class BatchEquivalenceTests(unittest.TestCase):
    def test_all_batch_topologies_match_standalone_logits_within_contract(self) -> None:
        result = run_batch_equivalence_check()
        self.assertTrue(result.passed, result.failures)
        self.assertLess(result.details["max_abs_logit_diff"], LOGIT_TOLERANCE)
        self.assertEqual(result.details["max_abs_logit_diff"], 0.0)

    def test_same_request_matches_reference_when_batch_members_change(self) -> None:
        config = KVConfig(
            page_tokens=4,
            kv_heads=1,
            head_dim=8,
            vocab_size=32,
            seed=12345,
            max_new_tokens=3,
        )
        prompt = [3, 7, 11, 19, 5, 23, 2, 17]
        reference = PagedKVService(config)
        reference.submit(prompt, request_id="target", max_new_tokens=3)
        reference_logits = [
            reference.step(["target"]).results[0].logits for _ in range(3)
        ]

        service = PagedKVService(config)
        service.submit(prompt, request_id="target", max_new_tokens=3)
        for index, tokens in enumerate(
            ([1, 2, 3, 4], [8, 9, 10, 11], [12, 13, 14, 15])
        ):
            service.submit(tokens, request_id=f"companion-{index}", max_new_tokens=3)

        schedules = [
            ["target", "companion-0"],
            ["target", "companion-1", "companion-2"],
            ["target"],
        ]
        for step_index, schedule in enumerate(schedules):
            result = service.step(schedule)
            difference = max_abs_difference(
                reference_logits[step_index], result.logits_by_id["target"]
            )
            self.assertLess(difference, LOGIT_TOLERANCE)


if __name__ == "__main__":
    unittest.main()
