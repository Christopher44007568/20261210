from __future__ import annotations

import json
import math
import unittest

from paircorr import CorrelationAccumulator, compute_correlation_matrix
from paircorr.native import backend_name


class TestHandComputed(unittest.TestCase):
    ROWS = [
        [1.0, 2.0, None],
        [2.0, 4.0, 10.0],
        [3.0, 6.0, 20.0],
        [4.0, None, 30.0],
        [5.0, 10.0, 40.0],
    ]

    def test_pair_counts_are_pairwise_complete(self):
        rep = CorrelationAccumulator(["a", "b", "c"]).update_batch(self.ROWS).report()
        self.assertEqual(rep.counts[0], [5, 4, 4])
        self.assertEqual(rep.counts[1], [4, 4, 3])
        self.assertEqual(rep.counts[2], [4, 3, 4])

    def test_perfect_linear_pairs(self):
        rep = CorrelationAccumulator(["a", "b", "c"]).update_batch(self.ROWS).report()
        for pair in (("a", "b"), ("a", "c"), ("b", "c")):
            result = rep.pair(*pair)
            self.assertEqual(result.status, "ok")
            self.assertAlmostEqual(result.correlation, 1.0, delta=1e-12)

    def test_incremental_matches_batch(self):
        batch = CorrelationAccumulator(["a", "b", "c"]).update_batch(self.ROWS).report().to_dict()
        inc = CorrelationAccumulator(["a", "b", "c"])
        for row in self.ROWS:
            inc.update(row)
        self.assertEqual(inc.report().to_dict(), batch)

    def test_default_names_and_inferred_width(self):
        acc = CorrelationAccumulator()
        acc.update([1.0, 2.0, 3.0])
        self.assertEqual(acc.variables, ["v0", "v1", "v2"])
        self.assertEqual(acc.n_variables, 3)

    def test_dict_rows_and_missing_keys(self):
        rows = [
            {"a": 1.0, "b": 2.0},
            {"a": 2.0},
            {"b": 6.0},
            {"a": 3.0, "b": 6.0},
        ]
        rep = compute_correlation_matrix(rows, ["a", "b"])
        # (0,0) and (3,3) both observed -> n=2 perfect; row1 lacks b, row2 lacks a.
        self.assertEqual(rep.counts[0][1], 2)
        self.assertEqual(rep.pair("a", "b").status, "ok")
        self.assertAlmostEqual(rep.pair("a", "b").correlation, 1.0, delta=1e-12)

    def test_dict_unknown_key_raises(self):
        acc = CorrelationAccumulator(["a"])
        with self.assertRaises(ValueError):
            acc.update({"a": 1.0, "z": 2.0})

    def test_row_length_mismatch_raises(self):
        acc = CorrelationAccumulator(n_variables=2)
        with self.assertRaises(ValueError):
            acc.update([1.0, 2.0, 3.0])

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            CorrelationAccumulator(["a", "a"])

    def test_bad_cell_type_raises(self):
        acc = CorrelationAccumulator(["a", "b"])
        with self.assertRaises(TypeError):
            acc.update([object(), 1.0])

    def test_missing_tokens_and_nan_inf(self):
        rows = [
            ["1", "10"],
            ["2", "NA"],
            ["3", float("nan")],
            [None, "40"],
            [float("inf"), "50"],
            ["6", "60"],
        ]
        rep = CorrelationAccumulator(["a", "b"]).update_batch(rows).report()
        # Valid paired rows: (1,10) and (6,60) only -> n=2.
        self.assertEqual(rep.counts[0][1], 2)

    def test_numeric_sentinel_missing(self):
        rows = [[1.0, 10.0], [2.0, -999.0], [3.0, 30.0]]
        rep = CorrelationAccumulator(["a", "b"], missing_values=[-999]).update_batch(rows).report()
        self.assertEqual(rep.counts[0][1], 2)

    def test_update_pair_primitive(self):
        acc = CorrelationAccumulator(["x", "y"])
        for x, y in ((1, 2), (2, 4), (3, 6), (4, 8)):
            acc.update_pair("x", "y", float(x), float(y))
        result = acc.report().pair(0, 1)
        self.assertEqual(result.n, 4)
        self.assertAlmostEqual(result.correlation, 1.0, delta=1e-12)
        with self.assertRaises(ValueError):
            acc.update_pair(0, 0, 1, 2)

    def test_json_report_is_strict_and_null_safe(self):
        rep = CorrelationAccumulator(["a", "b"]).update_batch([[1.0, None]]).report()
        text = rep.to_json()  # allow_nan=False must not raise
        parsed = json.loads(text)
        self.assertIsNone(parsed["correlations"][0][1])
        self.assertEqual(parsed["statuses"][0][1], "insufficient_samples")
        self.assertNotIn("NaN", text)

    def test_correlation_matrix_nan_view(self):
        rep = CorrelationAccumulator(["a", "b"]).update_batch([[1.0, None]]).report()
        matrix = rep.correlation_matrix()
        self.assertTrue(math.isnan(matrix[0][1]))
        zero_view = rep.correlation_matrix(nan_for_undefined=False)
        self.assertEqual(zero_view[0][1], 0.0)

    def test_backend_is_native_in_this_environment(self):
        # The bundled prebuilt core is part of the deliverable.
        self.assertEqual(backend_name(), "native")

    def test_per_row_string_tokens_use_slow_rule_path(self):
        acc = CorrelationAccumulator(["a", "b"])
        for row in [["1", "10"], ["2", "NA"], ["3", "20"], [None, "40"], ["6", "60"]]:
            acc.update(row)
        rep = acc.report()
        # Paired rows: (1,10), (3,20), (6,60) -> n=3, two missing cells.
        self.assertEqual(rep.counts[0][1], 3)
        self.assertEqual(rep.missing_cells, 2)
        self.assertEqual(rep.total_rows, 5)
        self.assertAlmostEqual(rep.correlations[0][1], 0.9762210399274298, delta=1e-12)

    def test_per_row_sentinel_and_nonfinite_counters(self):
        acc = CorrelationAccumulator(["a", "b"], missing_values=[-999])
        for row in [[1.0, 10.0], [2.0, -999.0], [3.0, 30.0], [4.0, 40.0]]:
            acc.update(row)
        rep = acc.report()
        self.assertEqual(rep.counts[0][1], 3)
        self.assertEqual(rep.missing_cells, 1)
        self.assertAlmostEqual(rep.correlations[0][1], 1.0, delta=1e-12)

        acc2 = CorrelationAccumulator(n_variables=2)
        for row in [[1.0, 2.0], [float("inf"), 3.0], [4.0, float("nan")], [5.0, 6.0]]:
            acc2.update(row)
        rep2 = acc2.report()
        self.assertEqual(rep2.counts[0][1], 2)
        self.assertEqual(rep2.missing_cells, 2)
        self.assertEqual(rep2.statuses[0][1], "ok")


if __name__ == "__main__":
    unittest.main()
