from __future__ import annotations

import random
import unittest
from collections import Counter

from frequent_candidates import FrequentCandidateSummary


class SmallExactTests(unittest.TestCase):
    def test_empty_summary(self):
        summary = FrequentCandidateSummary(candidate_slots=16)
        self.assertEqual(summary.total_updates, 0)
        self.assertEqual(summary.candidate_count, 0)
        self.assertEqual(summary.candidates(), [])
        self.assertEqual(summary.report_threshold(1), [])
        summary.close()

    def test_all_keys_exact_when_cardinality_within_capacity(self):
        keys = [1] * 12 + [2] * 7 + [3] * 3 + list(range(10, 25))
        exact = Counter(keys)
        summary = FrequentCandidateSummary(candidate_slots=64)
        summary.update_many(keys)

        self.assertEqual(summary.total_updates, len(keys))
        self.assertEqual(summary.candidate_count, len(exact))
        counts = summary.counts()
        self.assertEqual(counts, dict(exact))
        self.assertEqual([candidate.key for candidate in summary.candidates()[:3]], [1, 2, 3])
        summary.close()

    def test_reset_clears_epoch_and_native_state(self):
        summary = FrequentCandidateSummary(candidate_slots=32)
        summary.update_many([100] * 500 + [200] * 250 + list(range(1000)))
        self.assertGreater(summary.total_updates, 0)

        summary.reset()
        self.assertEqual(summary.total_updates, 0)
        self.assertEqual(summary.candidate_count, 0)
        self.assertEqual(summary.candidates(), [])
        self.assertEqual(summary.state_info()["active_candidates"], 0)

        summary.update_many([7] * 300 + [8] * 100)
        self.assertEqual(summary.counts(), {7: 300, 8: 100})
        summary.reset()
        self.assertEqual(summary.candidates(), [])
        summary.close()


class AccuracyAndRecallTests(unittest.TestCase):
    def test_random_stream_error_and_threshold_recall(self):
        rng = random.Random(424242)
        n_updates = 120_000
        domain = 8_000
        threshold = 2_000
        exact: Counter[int] = Counter()
        summary = FrequentCandidateSummary(candidate_slots=128)

        for start in range(0, n_updates, 5_000):
            chunk = []
            for _ in range(min(5_000, n_updates - start)):
                if rng.random() < 0.78:
                    key = rng.randrange(96)
                else:
                    key = 96 + rng.randrange(domain - 96)
                chunk.append(key)
            exact.update(chunk)
            summary.update_many(chunk)

        candidates = summary.candidates()
        self.assertLessEqual(len(candidates), 128)
        candidate_counts = summary.counts()

        for candidate in candidates:
            true_count = exact[candidate.key]
            self.assertLessEqual(true_count - candidate.count, summary.error_bound + 2)
            self.assertLessEqual(abs(candidate.count - true_count), n_updates // 100 + 1)

        threshold_keys = {key for key, count in exact.items() if count >= threshold}
        retained = set(candidate_counts)
        self.assertTrue(threshold_keys.issubset(retained),
                        f"missing={sorted(threshold_keys - retained)[:10]}")

        reported = {candidate.key for candidate in summary.report_threshold(threshold)}
        self.assertTrue(threshold_keys.issubset(reported))
        summary.close()

    def test_adversarial_exact_threshold_boundary_and_burst(self):
        rng = random.Random(20261210)
        n_updates = 1_000_000
        threshold = 10_000
        special_counts = [
            10_000,
            10_001,
            10_250,
            11_000,
            12_500,
            15_000,
            18_000,
            22_000,
        ]
        burst_key = 9_000_000_007
        burst_count = 80_000
        noise_domain = 120_000

        keys = []
        for index, count in enumerate(special_counts):
            keys.extend([10_000_000 + index] * count)
        keys.extend([burst_key] * burst_count)
        noise_count = n_updates - len(keys)
        keys.extend(rng.randrange(noise_domain) for _ in range(noise_count))
        rng.shuffle(keys)

        exact = Counter(keys)
        summary = FrequentCandidateSummary(candidate_slots=512)
        for start in range(0, n_updates, 100_000):
            summary.update_many(keys[start:start + 100_000])

        counts = summary.counts()
        required = {10_000_000 + index for index in range(len(special_counts))}
        required.add(burst_key)
        missing = required - set(counts)
        self.assertEqual(missing, set(), f"threshold misses: {sorted(missing)[:10]}")

        allowed_error = n_updates // 100
        for key in required:
            self.assertLessEqual(abs(counts[key] - exact[key]), allowed_error)

        worst_error = max(abs(count - exact[key]) for key, count in counts.items())
        self.assertLessEqual(worst_error, allowed_error)
        self.assertLessEqual(summary.candidate_count, 512)

        report = summary.report_threshold(threshold)
        self.assertTrue(required.issubset({candidate.key for candidate in report}))
        summary.close()


class MergeTests(unittest.TestCase):
    def test_merge_aggregates_same_object_without_duplicate_rows(self):
        first = FrequentCandidateSummary(candidate_slots=64)
        first.update_many([7] * 100)

        second = FrequentCandidateSummary(candidate_slots=64)
        second.update_many([7] * 100 + [8] * 5)

        merged = FrequentCandidateSummary.merge_shards([first, second], candidate_slots=64)
        counts = merged.counts()
        self.assertEqual(counts, {7: 200, 8: 5})
        self.assertEqual(merged.total_updates, 205)
        self.assertEqual(len(merged.candidates()), 2)
        first.close()
        second.close()
        merged.close()

    def test_merge_random_shards_matches_global_threshold_contract(self):
        rng = random.Random(99173)
        shard_count = 8
        shard_size = 75_000
        n_updates = shard_count * shard_size
        threshold = 6_000
        shards = [FrequentCandidateSummary(candidate_slots=256) for _ in range(shard_count)]
        exact: Counter[int] = Counter()

        for shard_index, summary in enumerate(shards):
            chunk = []
            for _ in range(shard_size):
                if rng.random() < 0.72:
                    key = rng.randrange(80)
                else:
                    key = 1_000 + rng.randrange(30_000)
                chunk.append(key)
            if shard_index == 0:
                chunk.extend([50_000_001] * 12_000)
            if shard_index == shard_count - 1:
                chunk.extend([50_000_002] * 9_000)
            exact.update(chunk)
            summary.update_many(chunk)

        merged = FrequentCandidateSummary.merge_shards(shards, candidate_slots=256)
        counts = merged.counts()
        self.assertEqual(len(counts), len(set(counts)))
        self.assertLessEqual(merged.candidate_count, 256)

        threshold_keys = {key for key, count in exact.items() if count >= threshold}
        missing = threshold_keys - set(counts)
        self.assertEqual(missing, set(), f"merged threshold misses: {sorted(missing)[:10]}")

        allowed_error = n_updates // 100
        for key, count in counts.items():
            self.assertLessEqual(abs(count - exact[key]), allowed_error,
                                 f"error for {key}: {count} vs {exact[key]}")

        for summary in shards:
            summary.close()
        merged.close()


class BytesAndStateTests(unittest.TestCase):
    def test_bytes_and_utf8_keys(self):
        summary = FrequentCandidateSummary(candidate_slots=32, key_kind="bytes")
        summary.update_many(["alpha", "alpha", "café", b"alpha", b"gamma"])
        counts = summary.counts()
        self.assertEqual(counts[b"alpha"], 3)
        self.assertEqual(counts[b"caf\xc3\xa9"], 1)
        self.assertEqual(counts[b"gamma"], 1)
        summary.close()

    def test_state_is_bounded_relative_to_large_cardinality(self):
        cardinality = 100_000
        summary = FrequentCandidateSummary(candidate_slots=512)
        chunk = [(index * 7) % cardinality for index in range(200_000)]
        summary.update_many(chunk)
        info = summary.state_info()
        self.assertEqual(info["reserved_slots"], 512)
        self.assertLessEqual(info["reserved_slots"] / cardinality, 0.02)
        self.assertLess(info["native_bytes"], 2_000_000)
        summary.close()


if __name__ == "__main__":
    unittest.main()
