import unittest

from permutation_tester import merge_shards, permutation_test
from permutation_tester.dataset import parse_groups
from permutation_tester.engine import evaluate_range, make_spec


DATA = {
    "control": [1, 1, 2, 3, 3, 5, 7, 7, 9],
    "treatment": [2, 4, 4, 6, 8, 8, 9, 12, 13, 15],
}


class ShardingWorkerTests(unittest.TestCase):
    def test_worker_counts_produce_identical_core(self) -> None:
        results = []
        for workers in (1, 2, 4):
            results.append(
                permutation_test(
                    groups=DATA,
                    alternative="two-sided",
                    n_permutations=512,
                    seed=20261210,
                    workers=workers,
                    shard_count=6,
                    keep_distribution=True,
                )
            )
        fingerprints = {result.fingerprint() for result in results}
        self.assertEqual(len(fingerprints), 1)
        for result in results[1:]:
            self.assertEqual(result.canonical_core(), results[0].canonical_core())

    def test_shard_counts_and_sizes_are_equivalent(self) -> None:
        baseline = permutation_test(
            groups=DATA, n_permutations=600, seed=7, shard_count=1, workers=1
        )
        for shard_count in (2, 3, 5, 8):
            result = permutation_test(
                groups=DATA, n_permutations=600, seed=7, shard_count=shard_count, workers=1
            )
            self.assertEqual(result.fingerprint(), baseline.fingerprint(), shard_count)
        sized = permutation_test(groups=DATA, n_permutations=600, seed=7, shard_size=37)
        self.assertEqual(sized.fingerprint(), baseline.fingerprint())

    def test_merge_shards_is_order_independent_and_accepts_empty(self) -> None:
        dataset = parse_groups(DATA)
        spec = make_spec(dataset, 123, "greater", keep_distribution=True)
        ranges = [(0, 100), (100, 200), (200, 200), (200, 300)]
        shards = [evaluate_range(spec, index, start, end) for index, (start, end) in enumerate(ranges)]
        merged_a = merge_shards(shards)
        merged_b = merge_shards(list(reversed(shards)))
        self.assertEqual(merged_a.evaluated, 300)
        self.assertEqual(merged_b.evaluated, 300)
        self.assertEqual(merged_a.count_greater, merged_b.count_greater)
        self.assertEqual(merged_a.count_two_sided, merged_b.count_two_sided)
        self.assertEqual(list(merged_a.distribution), list(merged_b.distribution))
        self.assertEqual(merge_shards([]).evaluated, 0)

    def test_process_pool_worker_result_matches_in_process(self) -> None:
        sequential = permutation_test(
            groups=DATA, alternative="less", n_permutations=128, seed=55, workers=1
        )
        parallel = permutation_test(
            groups=DATA, alternative="less", n_permutations=128, seed=55, workers=2
        )
        self.assertEqual(parallel.fingerprint(), sequential.fingerprint())


if __name__ == "__main__":
    unittest.main()
