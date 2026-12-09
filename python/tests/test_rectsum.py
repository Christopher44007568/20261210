import array
import copy
import os
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from rectsum2d import RectSum2D, RectSumError, rectangle_sum  # noqa: E402
from rectsum2d.exact import ExactRectSum2D  # noqa: E402


def py_reference(matrix, rect):
    return rectangle_sum(matrix, rect)


class RectSumCorrectnessTests(unittest.TestCase):
    def test_small_examples_and_boundaries(self):
        matrix = [[1, 2, 3], [4, 5, 6]]
        with RectSum2D(matrix) as engine:
            self.assertEqual(engine.query_one((0, 0, 2, 3)), 21)
            self.assertEqual(engine.query_inclusive((0, 0, 1, 2)), [21])
            self.assertEqual(engine.query_inclusive((1, 2, 1, 2)), [6])
            self.assertEqual(engine.query_one((0, 0, 1, 1)), 1)
            self.assertEqual(engine.query_one((1, 2, 2, 3)), 6)
            self.assertEqual(engine.query_one((0, 0, 0, 3)), 0)
            self.assertEqual(engine.query_one((1, 1, 1, 1)), 0)
            self.assertEqual(engine.query_one((2, 0, 2, 3)), 0)

    def test_coordinate_exchange_and_duplicates(self):
        matrix = [[-3, 7, 11], [2, -5, 4], [8, 9, -1]]
        rects = [
            (0, 0, 3, 3),
            (3, 3, 0, 0),
            (0, 2, 2, 3),
            (2, 3, 0, 2),
            (1, 1, 3, 3),
            (1, 1, 3, 3),
        ]
        with RectSum2D(matrix) as engine:
            actual = engine.query(rects)
        expected = [py_reference(matrix, rect) for rect in rects]
        self.assertEqual(actual, expected)
        self.assertEqual(actual[0], actual[1])
        self.assertEqual(actual[4], actual[5])

    def test_input_is_not_mutated(self):
        matrix = [[1, -2, 3], [4, 5, -6], [-7, 8, 9]]
        snapshot = copy.deepcopy(matrix)
        flat = array.array("q", (value for row in matrix for value in row))
        flat_before = flat.tobytes()
        with RectSum2D(matrix) as engine:
            engine.query([(0, 0, 3, 3), (1, 0, 3, 2), (0, 1, 2, 3)])
        self.assertEqual(matrix, snapshot)
        with RectSum2D(flat, rows=3, cols=3) as engine:
            engine.query([(0, 0, 3, 3)])
        self.assertEqual(flat.tobytes(), flat_before)

    def test_overflow_uses_exact_i128(self):
        matrix = [
            [2**63 - 1, 2**63 - 1],
            [-(2**63), -(2**63)],
        ]
        with RectSum2D(matrix) as engine:
            self.assertEqual(engine.accumulator_width, 16)
            self.assertEqual(engine.query_one((0, 0, 1, 2)), 2 * (2**63 - 1))
            self.assertEqual(engine.query_one((1, 0, 2, 2)), -2 * 2**63)
            self.assertEqual(engine.query_one((0, 0, 2, 2)), -2)
            with self.assertRaises(OverflowError):
                engine.query_i64([(0, 0, 1, 2)])

    def test_odd_shapes_and_tail_batches(self):
        rng = random.Random(20261210)
        for rows, cols in [(1, 1), (1, 33), (33, 1), (33, 17), (37, 65), (101, 103)]:
            matrix = [
                [rng.randint(-10_000, 10_000) for _ in range(cols)]
                for _ in range(rows)
            ]
            rects = []
            for _ in range(120):
                y0 = rng.randrange(rows + 1)
                y1 = rng.randrange(rows + 1)
                x0 = rng.randrange(cols + 1)
                x1 = rng.randrange(cols + 1)
                rects.append((y0, x0, y1, x1))
            rects.extend(
                [
                    (0, 0, rows, cols),
                    (rows - 1, cols - 1, rows, cols),
                    (0, 0, 1, 1),
                    (rows // 2, cols // 2, min(rows, rows // 2 + 7), min(cols, cols // 2 + 11)),
                ]
            )
            with RectSum2D(matrix) as engine:
                actual = engine.query(rects)
            expected = [py_reference(matrix, rect) for rect in rects]
            self.assertEqual(actual, expected, msg=f"shape {rows}x{cols}")

    def test_batch_order_matches_reference(self):
        rng = random.Random(987654)
        rows, cols = 257, 259
        matrix = [[rng.randint(-10**6, 10**6) for _ in range(cols)] for _ in range(rows)]
        rects = []
        for index in range(500):
            y0 = rng.randrange(rows)
            x0 = rng.randrange(cols)
            y1 = min(rows, y0 + rng.randrange(1, 80))
            x1 = min(cols, x0 + rng.randrange(1, 90))
            rects.append((y0, x0, y1, x1))
        with RectSum2D(matrix) as engine:
            actual = engine.query(rects)
        expected = [py_reference(matrix, rect) for rect in rects]
        self.assertEqual(actual, expected)

    def test_invalid_coordinates(self):
        with RectSum2D([[1, 2], [3, 4]]) as engine:
            with self.assertRaises(RectSumError):
                engine.query_one((0, 0, 3, 2))
            with self.assertRaises(RectSumError):
                engine.query_one((0, 0, 2, 3))

    def test_i64_batch_matches_exact_reference(self):
        rng = random.Random(24680)
        matrix = [[rng.randint(-1000, 1000) for _ in range(37)] for _ in range(41)]
        rects = [
            (
                rng.randrange(42),
                rng.randrange(38),
                rng.randrange(42),
                rng.randrange(38),
            )
            for _ in range(300)
        ]
        with RectSum2D(matrix) as engine:
            values = engine.query_i64(rects)
        self.assertEqual(len(values), len(rects))
        for rect, value in zip(rects, values):
            self.assertEqual(int(value), py_reference(matrix, rect))

    def test_int32_input_path(self):
        matrix = [[1, -2, 3], [4, 5, -6]]
        with RectSum2D(matrix, dtype="i32") as engine:
            self.assertEqual(engine.kind, "i32")
            self.assertEqual(engine.accumulator_width, 8)
            self.assertEqual(engine.query_one((0, 0, 2, 3)), 5)
            self.assertEqual(engine.query_one((2, 3, 0, 0)), 5)

        flat = array.array("i", [10, 20, 30, 40])
        with RectSum2D(flat, rows=2, cols=2) as engine:
            self.assertEqual(engine.query([(0, 0, 2, 2), (1, 1, 2, 2)]), [100, 40])

    def test_arbitrary_precision_python_backend(self):
        huge = 10**100
        matrix = [[huge, -huge], [huge + 1, 2]]
        with ExactRectSum2D(matrix) as engine:
            self.assertEqual(engine.query_one((0, 0, 2, 2)), huge + 3)
            self.assertEqual(engine.query_inclusive((0, 0, 0, 0)), [huge])
            self.assertEqual(engine.query_inclusive((1, 1, 1, 1)), [2])
            self.assertEqual(
                engine.query([(0, 0, 1, 2), (1, 0, 2, 2)]),
                [0, huge + 3],
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
