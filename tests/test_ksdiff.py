from __future__ import annotations

import json
import math
import random
import sys
import unittest
import io
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ksdiff import KSDiffer, ks_diff, ks_diff_chunks, ks_two_sample, native_available
from ksdiff.cli import run_cli
from ksdiff.normalize import is_missing_value


def local_missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def brute_force_ks(a: list[object], b: list[object]):
    """Small independent right-CDF oracle with exact rational tie selection."""
    valid_a = [x for x in a if not local_missing(x)]
    valid_b = [x for x in b if not local_missing(x)]
    na = len(valid_a)
    nb = len(valid_b)
    if na == 0 and nb == 0:
        return 0.0, None, "both_empty"
    if na == 0 or nb == 0:
        location = max(valid_b if na == 0 else valid_a)
        return 1.0, location, "one_empty"

    coordinates = sorted(set(valid_a + valid_b))
    best_num = -1
    best_location = None
    for x in coordinates:
        count_a = sum(1 for value in valid_a if value <= x)
        count_b = sum(1 for value in valid_b if value <= x)
        numerator = abs(count_a * nb - count_b * na)
        if numerator > best_num:
            best_num = numerator
            best_location = x
    return best_num / (na * nb), best_location, "ok"


def partition(values: list, size: int) -> list[list]:
    return [values[i : i + size] for i in range(0, len(values), size)]


class ExactReferenceTests(unittest.TestCase):
    def assertMatchesBrute(self, a, b, backend="python"):
        expected_d, expected_location, expected_status = brute_force_ks(a, b)
        result = ks_diff(a, b, backend=backend, p_value=False)
        self.assertEqual(result.status, expected_status)
        self.assertEqual(result.statistic, expected_d)
        self.assertEqual(result.location, expected_location)
        if expected_status == "ok":
            self.assertEqual(result.best_numerator / result.denominator, expected_d)
        return result

    def test_hand_cases_against_brute_oracle(self):
        cases = [
            ([1, 1, 2, 3], [2, 2, 3, 4]),
            ([0, 1, 2, 3, 4], [0, 1, 2, 3, 4]),
            ([1, 1, 1, 2, 2, 3], [1, 1, 3, 3]),
            ([1, 3, 10, 11, 12, 13], [3, 3, 3, 10, 11, 12]),
            ([0, 0, 10], [0]),
            ([100, 101, 102], [0, 50, 100, 101]),
            ([1.0, 1.000000000001, 2.0], [1.0, 2.0]),
            ([math.nextafter(1.0, 2.0), 2.0], [1.0, 2.0]),
            ([-1.0, -0.0, 0.0, 1.0], [-0.0, 0.0, 1.0, 2.0]),
            ([1, None, 2, float("nan"), 3], [None, 2, 2, float("nan"), 4]),
        ]
        for a, b in cases:
            with self.subTest(a=a, b=b):
                self.assertMatchesBrute(a, b, backend="python")
                if native_available():
                    native_result = self.assertMatchesBrute(a, b, backend="native")
                    python_result = ks_diff(a, b, backend="python", p_value=False)
                    self.assertEqual(native_result.statistic, python_result.statistic)
                    self.assertEqual(native_result.location, python_result.location)

    def test_random_integer_and_float_fuzz(self):
        rng = random.Random(20261210)
        for case_index in range(120):
            scale = rng.choice([3, 8, 20, 100])
            na = rng.randrange(0, 90)
            nb = rng.randrange(0, 90)
            if case_index % 3 == 0:
                a = [rng.randrange(-scale, scale + 1) for _ in range(na)]
                b = [rng.randrange(-scale, scale + 1) for _ in range(nb)]
            else:
                a = [round(rng.random() * scale, rng.choice([0, 1, 3, 9])) for _ in range(na)]
                b = [round(rng.random() * scale, rng.choice([0, 1, 3, 9])) for _ in range(nb)]
            if case_index % 7 == 0 and a:
                a[rng.randrange(len(a))] = None
            if case_index % 11 == 0 and b:
                b[rng.randrange(len(b))] = float("nan")

            with self.subTest(case=case_index):
                python_result = self.assertMatchesBrute(a, b, backend="python")
                if native_available() and python_result.status == "ok":
                    native_result = ks_diff(a, b, backend="native", p_value=False)
                    self.assertEqual(native_result.statistic, python_result.statistic)
                    self.assertEqual(native_result.location, python_result.location)
                    self.assertEqual(native_result.n_a, python_result.n_a)
                    self.assertEqual(native_result.n_b, python_result.n_b)

    def test_exact_tie_uses_smallest_coordinate(self):
        a = [1, 3, 10, 11, 12, 13]
        b = [3, 3, 3, 10, 11, 12]
        result = ks_diff(a, b, backend="python", p_value=False)
        self.assertEqual(result.statistic, 1 / 6)
        self.assertEqual(result.location, 1)
        self.assertEqual(result.direction, 1)
        self.assertEqual(result.d_plus, 1 / 6)
        self.assertEqual(result.d_plus_location, 1)
        self.assertEqual(result.d_minus, 1 / 6)
        self.assertEqual(result.d_minus_location, 3)

        if native_available():
            native = ks_diff(a, b, backend="native", p_value=False)
            self.assertEqual((native.statistic, native.location), (1 / 6, 1))
            self.assertEqual(native.d_minus_location, 3)

    def test_all_equal_is_zero_at_common_value(self):
        result = ks_diff([5, 5, 5], [5, 5], p_value=False)
        self.assertEqual(result.statistic, 0.0)
        self.assertEqual(result.location, 5)
        self.assertEqual(result.direction, 0)

    def test_empty_groups_are_explicit(self):
        one_a_empty = ks_diff([], [1, 2, 3], p_value=False)
        self.assertEqual(one_a_empty.status, "one_empty")
        self.assertEqual((one_a_empty.statistic, one_a_empty.location), (1.0, 3))
        self.assertEqual(one_a_empty.direction, -1)
        self.assertIsNone(one_a_empty.p_value)

        one_b_empty = ks_diff([1, 2, 3], [], p_value=False)
        self.assertEqual(one_b_empty.status, "one_empty")
        self.assertEqual((one_b_empty.statistic, one_b_empty.location), (1.0, 3))
        self.assertEqual(one_b_empty.direction, 1)

        both_empty = ks_diff([], [], p_value=False)
        self.assertEqual(both_empty.status, "both_empty")
        self.assertEqual(both_empty.statistic, 0.0)
        self.assertIsNone(both_empty.location)
        self.assertEqual(both_empty.n_a, 0)
        self.assertEqual(both_empty.n_b, 0)

        only_missing = ks_diff([None, float("nan")], [None], p_value=False)
        self.assertEqual(only_missing.status, "both_empty")
        self.assertEqual(only_missing.missing_a, 2)
        self.assertEqual(only_missing.missing_b, 1)

    def test_missing_is_never_zero(self):
        result = ks_diff([None, float("nan"), -1.0], [0.0], backend="native", p_value=False)
        self.assertEqual(result.n_a, 1)
        self.assertEqual(result.n_b, 1)
        self.assertEqual(result.missing_a, 2)
        self.assertEqual((result.statistic, result.location), (1.0, -1.0))

        sentinel = ks_diff([-999, 10], [0], missing_values=[-999], p_value=False)
        self.assertEqual(sentinel.missing_a, 1)
        self.assertEqual(sentinel.n_a, 1)
        self.assertEqual((sentinel.statistic, sentinel.location), (1.0, 0))

        self.assertTrue(is_missing_value(None))
        self.assertTrue(is_missing_value(float("nan")))
        self.assertTrue(is_missing_value("NA"))
        self.assertFalse(is_missing_value(0))
        self.assertFalse(is_missing_value(0.0))


class ChunkOrderTests(unittest.TestCase):
    def setUp(self):
        rng = random.Random(987654)
        self.a = [rng.randrange(-30, 31) for _ in range(2500)]
        self.b = [round(rng.random() * 40, 6) for _ in range(2700)]
        for index in range(0, len(self.a), 137):
            self.a[index] = None if index % 2 else float("nan")
        for index in range(0, len(self.b), 151):
            self.b[index] = None
        self.base = ks_diff(self.a, self.b, backend="python", p_value=False)

    def assertSameAnswer(self, result):
        self.assertEqual(result.statistic, self.base.statistic)
        self.assertEqual(result.location, self.base.location)
        self.assertEqual(result.n_a, self.base.n_a)
        self.assertEqual(result.n_b, self.base.n_b)
        self.assertEqual(result.missing_a, self.base.missing_a)
        self.assertEqual(result.missing_b, self.base.missing_b)
        self.assertEqual(result.d_plus, self.base.d_plus)
        self.assertEqual(result.d_minus, self.base.d_minus)

    def test_chunk_boundaries_and_forward_reverse_order(self):
        for sizes_a, sizes_b in [((37,), (53,)), ((1,), (1,)), ((10000,), (10000,))]:
            chunks_a = partition(self.a, sizes_a[0])
            chunks_b = partition(self.b, sizes_b[0])
            forward = ks_diff_chunks(chunks_a, chunks_b, backend="native", p_value=False)
            self.assertSameAnswer(forward)

            reversed_a = list(reversed(chunks_a))
            reversed_b = list(reversed(chunks_b))
            reversed_result = ks_diff_chunks(
                reversed_a, reversed_b, backend="native", p_value=False
            )
            self.assertSameAnswer(reversed_result)

    def test_permuted_chunks_and_repeated_runs(self):
        chunks_a = partition(self.a, 113)
        chunks_b = partition(self.b, 127)
        rng = random.Random(424242)
        for trial in range(5):
            perm_a = chunks_a[:]
            perm_b = chunks_b[:]
            rng.shuffle(perm_a)
            rng.shuffle(perm_b)
            differ = KSDiffer(backend="native", p_value=False)
            differ.add_chunks(perm_a, perm_b)
            first = differ.result()
            second = differ.result()
            self.assertSameAnswer(first)
            self.assertEqual((first.statistic, first.location),
                             (second.statistic, second.location))

    def test_interleaved_chunk_pair_api_and_empty_chunks(self):
        chunks_a = partition(self.a, 211)
        chunks_b = partition(self.b, 233)
        differ = KSDiffer(backend="python", p_value=False)
        pairs = zip(chunks_a, chunks_b)
        differ.add_ordered_chunk_pairs(pairs)
        differ.add_a([])
        differ.add_b(())
        differ.add_chunk("control", [])
        differ.add_chunk("treatment", [])
        self.assertSameAnswer(differ.result())

    def test_group_aliases_and_unordered_chunk_calls(self):
        differ = KSDiffer(backend="native", p_value=False)
        differ.add_treatment(partition(self.b, 100)[0])
        differ.add_control(partition(self.a, 100)[0])
        for chunk in partition(self.b, 100)[1:]:
            differ.add_chunk(1, chunk)
        for chunk in partition(self.a, 100)[1:]:
            differ.add_chunk(0, chunk)
        self.assertSameAnswer(differ.result())


class ApiAndReportTests(unittest.TestCase):
    def test_tuple_unpack_alias_and_json_dict(self):
        a = [0, 1, 2, 3, 4]
        b = [0, 1, 1, 3, 4]
        result = ks_two_sample(a, b, p_value=True)
        statistic, location = result
        self.assertEqual(statistic, result.statistic)
        self.assertEqual(location, result.location)
        payload = result.to_dict()
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        self.assertIn("statistic", encoded)
        self.assertIn("location", encoded)
        self.assertIsInstance(result.p_value, float)
        self.assertFalse(result.significant)

    def test_separated_large_groups_are_significant(self):
        result = ks_diff([0] * 1000, [1] * 1000, p_value=True)
        self.assertEqual(result.statistic, 1.0)
        self.assertEqual(result.location, 0)
        self.assertEqual(result.p_value, 0.0)
        self.assertTrue(result.significant)

    def test_invalid_backend_and_alpha(self):
        with self.assertRaises(ValueError):
            ks_diff([1], [2], backend="unknown")
        with self.assertRaises(ValueError):
            ks_diff([1], [2], alpha=0.0)
        with self.assertRaises(ValueError):
            KSDiffer(backend="bad").result()

    def test_original_lists_and_arrays_are_not_mutated(self):
        import array

        a = [3.0, 1.0, 2.0]
        b = [2.0, 4.0, 1.0]
        a_copy = a[:]
        b_copy = b[:]
        ks_diff(a, b, backend="native", p_value=False)
        self.assertEqual(a, a_copy)
        self.assertEqual(b, b_copy)

        arr_a = array.array("d", [3.0, 1.0, 2.0])
        arr_b = array.array("d", [2.0, 4.0, 1.0])
        arr_a_copy = arr_a[:]
        arr_b_copy = arr_b[:]
        ks_diff(arr_a, arr_b, backend="native", p_value=False)
        self.assertEqual(arr_a, arr_a_copy)
        self.assertEqual(arr_b, arr_b_copy)


class CliTests(unittest.TestCase):
    def test_csv_cli_json_skips_header_and_counts_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            path_a = Path(temporary) / "a.csv"
            path_b = Path(temporary) / "b.csv"
            path_a.write_text("value\n0.1\n0.2\nNA\n", encoding="utf-8")
            path_b.write_text("value\n0.2\n0.3\n", encoding="utf-8")

            output = io.StringIO()
            old_stdout = sys.stdout
            sys.stdout = output
            try:
                rc = run_cli(
                    [str(path_a), str(path_b), "--json", "--no-pvalue"]
                )
            finally:
                sys.stdout = old_stdout

            self.assertEqual(rc, 0)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["n_a"], 2)
            self.assertEqual(payload["n_b"], 2)
            self.assertEqual(payload["missing_a"], 1)
            self.assertEqual(payload["statistic"], 0.5)
            self.assertEqual(payload["location"], 0.1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
