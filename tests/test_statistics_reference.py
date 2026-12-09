import itertools
import math
import unittest

from permutation_tester import permutation_test
from permutation_tester.dataset import parse_groups
from permutation_tester.reference import exhaustive_two_group, sequential_canonical_reference


class StatisticsReferenceTests(unittest.TestCase):
    def test_exhaustive_matches_independent_combinations_with_duplicates(self) -> None:
        data = {"A": [1, 1, 2, 2, 3], "B": [2, 2, 3, 3, 4, 4, 5]}
        result = permutation_test(groups=data, exhaustive=True, alternative="two-sided")
        dataset = parse_groups(data)
        reference = exhaustive_two_group(dataset, "two-sided")

        a, b = dataset.sizes
        total = dataset.total_sum
        observed = dataset.observed_statistic
        expected_count = 0
        for chosen in itertools.combinations(range(dataset.n_samples), a):
            sum_a = math.fsum(dataset.values[index] for index in chosen)
            statistic = sum_a / a - (total - sum_a) / b
            if abs(statistic) >= abs(observed):
                expected_count += 1

        self.assertEqual(reference.evaluated, math.comb(dataset.n_samples, a))
        self.assertEqual(result.extreme_count, expected_count)
        self.assertEqual(result.p_value, expected_count / reference.evaluated)
        self.assertEqual(result.correction, "exhaustive_enumeration")

    def test_tail_directions_and_orientation(self) -> None:
        high_first = {"high": [10, 11, 12, 13, 14, 15], "low": [0, 1, 2, 3, 4, 5]}
        greater = permutation_test(groups=high_first, alternative="greater", n_permutations=1200, seed=11)
        less = permutation_test(groups=high_first, alternative="less", n_permutations=1200, seed=11)
        two = permutation_test(groups=high_first, alternative="two-sided", n_permutations=1200, seed=11)
        self.assertGreater(greater.statistic, 0)
        self.assertLess(greater.p_value, 0.01)
        self.assertGreater(less.p_value, 0.9)
        self.assertLess(two.p_value, 0.01)
        self.assertEqual(greater.tail, "upper")
        self.assertEqual(less.tail, "lower")
        self.assertEqual(two.tail, "both")

    def test_canonical_reference_matches_batched_result(self) -> None:
        data = {"A": [1, 2, 2, 3, 4], "B": [2, 3, 4, 4, 5, 6]}
        result = permutation_test(
            groups=data,
            alternative="two-sided",
            n_permutations=337,
            seed=99,
            shard_count=5,
            workers=1,
            ci_method="wilson",
        )
        dataset = parse_groups(data)
        reference = sequential_canonical_reference(dataset, 337, 99, "two-sided")
        self.assertEqual(result.extreme_count, reference.count_two_sided)
        self.assertEqual(result.evaluated_permutations, reference.evaluated)
        expected_p = (reference.count_two_sided + 1) / (337 + 1)
        self.assertEqual(result.p_value, expected_p)
        self.assertAlmostEqual(result.p_confidence_interval.lower, 0.0, places=12) if reference.count_two_sided == 0 else None

    def test_fixed_seed_repeat_bitwise(self) -> None:
        data = [[0, 1, 2, 2, 3], [4, 5, 5, 6, 7, 8]]
        first = permutation_test(data, n_permutations=256, seed=20261210, keep_distribution=True)
        second = permutation_test(data, n_permutations=256, seed=20261210, keep_distribution=True)
        self.assertEqual(first.fingerprint(), second.fingerprint())
        self.assertEqual(first.canonical_core(), second.canonical_core())

    def test_three_group_mean_range_worker_invariant(self) -> None:
        data = {"a": [1, 2, 3], "b": [4, 5, 6, 7], "c": [8, 9, 10]}
        sequential = permutation_test(
            groups=data,
            statistic="mean_range",
            alternative="greater",
            n_permutations=240,
            seed=5,
            workers=1,
        )
        parallel = permutation_test(
            groups=data,
            statistic="mean_range",
            alternative="greater",
            n_permutations=240,
            seed=5,
            workers=2,
        )
        self.assertEqual(sequential.statistic, 7.0)
        self.assertEqual(sequential.fingerprint(), parallel.fingerprint())


if __name__ == "__main__":
    unittest.main()
