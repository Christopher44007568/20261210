import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acceptance as acceptance_reference


class HighPrecisionReferenceTests(unittest.TestCase):
    def test_known_2x2_pearson_and_tail(self) -> None:
        reference = acceptance_reference.batch_reference(
            [
                ("r1", "c1", 10),
                ("r1", "c2", 20),
                ("r2", "c1", 30),
                ("r2", "c2", 40),
            ]
        )
        self.assertEqual(reference["status"], "ok")
        self.assertEqual(reference["df"], 1)
        self.assertAlmostEqual(reference["chi2"], 0.7936507936507936, delta=1e-14)
        self.assertAlmostEqual(reference["p_value"], 0.37299848361348714, delta=1e-12)
        self.assertAlmostEqual(
            reference["p_value"],
            math.erfc(math.sqrt(0.7936507936507936 / 2.0)),
            delta=1e-12,
        )

    def test_sparse_diagonal_includes_missing_cells(self) -> None:
        reference = acceptance_reference.batch_reference([("a", "x", 1), ("b", "y", 1)])
        self.assertEqual(reference["cell_count"], 4)
        self.assertEqual(reference["nonzero_cell_count"], 2)
        self.assertAlmostEqual(reference["chi2"], 2.0, delta=1e-14)
        self.assertAlmostEqual(reference["p_value"], 0.15729920705028488, delta=1e-12)

    def test_empty_and_degenerate_statuses(self) -> None:
        empty = acceptance_reference.batch_reference(
            [], declared_rows=("ghost",), declared_columns=("ghost-col",)
        )
        self.assertEqual(empty["status"], "empty")
        self.assertEqual(empty["p_value"], 1.0)
        self.assertEqual(empty["row_categories"], ["ghost"])
        self.assertEqual(empty["column_categories"], ["ghost-col"])

        single = acceptance_reference.batch_reference([("only", "cell", 1)])
        self.assertEqual(single["status"], "single_category")
        self.assertEqual(single["conclusion"], "single_category_not_tested")

        one_row = acceptance_reference.batch_reference(
            [("group", "a", 1), ("group", "b", 2)]
        )
        self.assertEqual(one_row["status"], "degenerate_dimension")

    def test_shard_counts_are_additive(self) -> None:
        first = [("a", "x", 2), ("a", "y", 3)]
        second = [("b", "x", 4), ("b", "y", 5)]
        combined = acceptance_reference.batch_reference([*first, *second])
        self.assertEqual(combined["total"], 14)
        self.assertEqual(combined["row_margins"], [5, 9])
        self.assertEqual(combined["column_margins"], [6, 8])
        self.assertEqual(
            combined["counts"]["a\x1fx"],
            2,
        )
        self.assertEqual(combined["counts"]["b\x1fy"], 5)


if __name__ == "__main__":
    unittest.main()
