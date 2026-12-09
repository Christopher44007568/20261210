from __future__ import annotations

import json
import unittest

from paircorr import CorrelationAccumulator


class TestZeroVarianceStatuses(unittest.TestCase):
    def check(self, rows, expected):
        rep = CorrelationAccumulator(["x", "y"]).update_batch(rows).report()
        self.assertEqual(rep.statuses[0][1], expected)
        if expected == "ok":
            self.assertIsNotNone(rep.correlations[0][1])
        else:
            self.assertIsNone(rep.correlations[0][1])
            text = rep.to_json()
            self.assertNotIn("NaN", text)
            self.assertEqual(json.loads(text)["correlations"][0][1], None)

    def test_empty(self):
        self.check([], "insufficient_samples")

    def test_single_pair(self):
        self.check([[1.0, 2.0]], "insufficient_samples")

    def test_only_one_valid_pair_after_missing(self):
        self.check([[1.0, None], [None, 2.0], [3.0, 4.0]], "insufficient_samples")

    def test_constant_x(self):
        self.check([[1.0, 2.0], [1.0, 3.0], [1.0, 4.0], [1.0, 5.0]], "zero_variance_x")

    def test_constant_y(self):
        self.check([[2.0, 9.0], [3.0, 9.0], [4.0, 9.0]], "zero_variance_y")

    def test_both_constant(self):
        self.check([[5.0, 7.0], [5.0, 7.0], [5.0, 7.0]], "zero_variance_both")

    def test_constant_subset_defined_by_pairwise_missing(self):
        # On the paired subset (rows 0,2,3) x is always 1 -> zero_variance_x,
        # even though x varies in rows where y is missing.
        rows = [[1.0, 2.0], [99.0, None], [1.0, 4.0], [1.0, 5.0]]
        self.check(rows, "zero_variance_x")

    def test_diagonal_constant_status(self):
        rep = CorrelationAccumulator(["z"]).update_batch([[3.0], [3.0], [3.0]]).report()
        self.assertEqual(rep.statuses[0][0], "zero_variance_x")
        self.assertIsNone(rep.correlations[0][0])

    def test_diagonal_ok(self):
        rep = CorrelationAccumulator(["z"]).update_batch([[1.0], [2.0], [3.0]]).report()
        self.assertEqual(rep.statuses[0][0], "ok")
        self.assertEqual(rep.correlations[0][0], 1.0)

    def test_status_descriptions_complete(self):
        from paircorr import STATUS_LABELS
        for status in (
            "ok", "insufficient_samples", "zero_variance_x",
            "zero_variance_y", "zero_variance_both",
        ):
            self.assertTrue(STATUS_LABELS[status])


if __name__ == "__main__":
    unittest.main()
