import unittest

from permutation_tester import EmptyGroupError, PermutationTestError, permutation_test
from permutation_tester.dataset import parse_groups


class DatasetTests(unittest.TestCase):
    def test_mapping_unbalanced_and_duplicates(self) -> None:
        dataset = parse_groups(
            {"control": [1, 1, 2, 3], "treatment": [2, 2, 4, 5, 5, 7, 8]}
        )
        self.assertEqual(dataset.sizes, (4, 7))
        self.assertEqual(dataset.n_samples, 11)
        self.assertEqual(len(dataset.values), 11)
        self.assertAlmostEqual(dataset.observed_statistic, (7 / 4) - (33 / 7), places=12)

    def test_long_format(self) -> None:
        dataset = parse_groups(
            values=[1, 2, 3, 4], labels=["a", "a", "b", "b"], group_order=["a", "b"]
        )
        self.assertEqual(dataset.names, ("a", "b"))
        self.assertEqual(dataset.sizes, (2, 2))

    def test_empty_mapping_group_raises_named_error(self) -> None:
        with self.assertRaises(EmptyGroupError) as context:
            permutation_test({"a": [1, 2], "b": []}, n_permutations=10)
        self.assertEqual(context.exception.group_name, "b")
        self.assertIn("empty", str(context.exception).lower())

    def test_empty_sequence_group_raises(self) -> None:
        with self.assertRaises(EmptyGroupError):
            permutation_test([[1, 2], []], n_permutations=10)

    def test_long_format_declared_empty_group_raises(self) -> None:
        with self.assertRaises(EmptyGroupError):
            parse_groups(
                values=[1, 2, 3],
                labels=["a", "a", "b"],
                group_order=["a", "b", "c"],
            )

    def test_public_api_reports_declared_empty_long_group(self) -> None:
        with self.assertRaises(EmptyGroupError):
            permutation_test(
                values=[1, 2, 3],
                labels=["a", "a", "b"],
                group_order=["a", "b", "c"],
                n_permutations=10,
            )

    def test_invalid_options(self) -> None:
        with self.assertRaises(PermutationTestError):
            permutation_test([1, 2], [3, 4], n_permutations=0)
        with self.assertRaises(PermutationTestError):
            permutation_test([1, 2], [3, 4], alternative="sideways")
        with self.assertRaises(PermutationTestError):
            permutation_test([1, 2], [3, 4], workers=0)

    def test_non_finite_rejected(self) -> None:
        with self.assertRaises(PermutationTestError):
            permutation_test({"a": [1.0, float("nan")], "b": [2.0, 3.0]}, n_permutations=10)


if __name__ == "__main__":
    unittest.main()
