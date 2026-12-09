from __future__ import annotations

import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elias_fano import EliasFano, merge_all, merge_adjacent
from elias_fano.core import UINT64_MAX
from elias_fano.native import native_kernel


class BuildAndTraversalTests(unittest.TestCase):
    def test_empty_table(self) -> None:
        table = EliasFano.build([])
        self.assertEqual(len(table), 0)
        self.assertEqual(table.to_list(), [])
        self.assertFalse(table.contains(0))
        self.assertEqual(table.multiplicity(0), 0)
        self.assertEqual(table.to_bytes(), EliasFano.from_bytes(table.to_bytes()).to_bytes())

    def test_u64_boundaries_and_extreme_gaps(self) -> None:
        values = [0, 1, (1 << 31) - 1, 1 << 31, (1 << 63) - 1, 1 << 63, UINT64_MAX]
        table = EliasFano.build(values)
        self.assertEqual(table.to_list(), sorted(values))
        for value in values:
            self.assertTrue(table.contains(value))
            self.assertEqual(table.multiplicity(value), 1)
        for query in [-1, None, "1", 1.0, UINT64_MAX + 1, 2**128]:
            self.assertFalse(table.contains(query))

    def test_duplicates_are_preserved(self) -> None:
        values = [7, 7, 7, 0, 0, 42, 42, 42, 42, UINT64_MAX, UINT64_MAX]
        rng = random.Random(7)
        rng.shuffle(values)
        table = EliasFano.build(values)
        expected = sorted(values)
        self.assertEqual(table.to_list(), expected)
        for value in set(expected):
            self.assertTrue(table.contains(value))
            self.assertEqual(table.multiplicity(value), expected.count(value))

    def test_exhaustive_small_universe_with_repeats(self) -> None:
        values = []
        for value in range(64):
            values.extend([value] * ((value % 5) + 1))
        random.Random(11).shuffle(values)
        table = EliasFano.build(values)
        for query in range(128):
            self.assertEqual(table.contains(query), query in values, query)
            self.assertEqual(table.multiplicity(query), values.count(query))

    def test_cross_word_duplicate_run_boundary(self) -> None:
        low_bits = 25
        block = 1 << low_bits
        first_crossing = (43 << low_bits) | 1
        second_crossing = (43 << low_bits) | 2
        values = [0] * 20 + [first_crossing, second_crossing]
        table = EliasFano.build(values, low_bits=low_bits)

        self.assertEqual(table._rank_stride, 1)
        self.assertEqual(table[20], first_crossing)
        self.assertEqual(table[21], second_crossing)
        self.assertTrue(table.contains(second_crossing))
        self.assertTrue(table._contains_python(second_crossing))
        self.assertEqual(table.multiplicity(second_crossing), 1)
        self.assertEqual(table.to_list(), values)

    def test_serialization_roundtrip_and_file(self) -> None:
        values = [0, 1, 2, 2, 10**18, UINT64_MAX]
        table = EliasFano.build(values)
        encoded = table.to_bytes()
        restored = EliasFano.from_bytes(encoded)
        self.assertEqual(restored.to_list(), table.to_list())
        self.assertEqual(restored.encoded_size, table.encoded_size)
        for value in values + [3, 10**18 - 1]:
            self.assertEqual(restored.contains(value), value in values)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "table.efan"
            table.save(str(path))
            loaded = EliasFano.load(str(path))
            self.assertEqual(loaded.to_list(), values)

    def test_truncated_container_is_rejected(self) -> None:
        table = EliasFano.build([1, 2, 3])
        with self.assertRaises(ValueError):
            EliasFano.from_bytes(table.to_bytes()[:-3])
        with self.assertRaises(ValueError):
            EliasFano.from_bytes(b"not-an-efano-container")


class RandomizedReferenceTests(unittest.TestCase):
    def test_random_multisets_match_sorted_reference(self) -> None:
        rng = random.Random(50138)
        universes = (16, 1024, 1 << 16, 1 << 32, 1 << 64)
        for trial in range(90):
            universe = rng.choice(universes)
            count = rng.randrange(0, 140)
            values = [rng.randrange(universe) for _ in range(count)]
            if rng.random() < 0.45 and values:
                values.extend(rng.choices(values, k=rng.randrange(1, 12)))
            rng.shuffle(values)

            table = EliasFano.build(values)
            expected = sorted(values)
            self.assertEqual(table.to_list(), expected)

            queries = set(expected)
            queries.update(rng.randrange(universe) for _ in range(160))
            queries.update((0, universe - 1, UINT64_MAX))
            for query in queries:
                if query > UINT64_MAX:
                    continue
                expected_member = query in expected
                self.assertEqual(table.contains(query), expected_member, (trial, query))
                self.assertEqual(table._contains_python(query), expected_member)
                self.assertEqual(table.multiplicity(query), expected.count(query))

    def test_ctypes_kernel_matches_python_reference(self) -> None:
        if native_kernel is None:
            self.skipTest("ctypes native library is not built")
        rng = random.Random(909)
        values = sorted(rng.randrange(1 << 32) for _ in range(500))
        table = EliasFano.build(values)
        queries = values[::20] + [rng.randrange(1 << 32) for _ in range(100)]
        for query in queries:
            result = native_kernel.contains(
                table._count,
                table._low_bits,
                table._rank_stride,
                table._high_bit_length,
                table._maximum,
                query,
                table._low_words,
                table._high_words,
                table._rank_blocks,
            )
            self.assertEqual(bool(result), query in values, query)


class MergeTests(unittest.TestCase):
    def test_merge_empty_and_overlapping_duplicates(self) -> None:
        empty = EliasFano.build([])
        left = EliasFano.build([1, 1, 3])
        right = EliasFano.build([1, 2, 3, 3])

        merged = merge_adjacent(left, right)
        self.assertEqual(merged.to_list(), [1, 1, 1, 2, 3, 3, 3])
        self.assertTrue(merged.is_sorted())
        self.assertEqual(merge_adjacent(empty, right).to_list(), right.to_list())
        self.assertEqual(merge_adjacent(left, empty).to_list(), left.to_list())
        self.assertEqual(merge_adjacent(empty, empty).to_list(), [])

    def test_merge_partitions_preserves_order_and_multiplicity(self) -> None:
        rng = random.Random(31337)
        values = sorted(rng.randrange(1 << 24) for _ in range(3000))
        values.extend(rng.choice(values) for _ in range(300))
        values.sort()

        cut1 = 1000
        cut2 = 2200
        first = EliasFano.build(values[:cut1])
        second = EliasFano.build(values[cut1:cut2])
        third = EliasFano.build(values[cut2:])

        merged_pair = merge_adjacent(first, second)
        self.assertEqual(merged_pair.to_list(), values[:cut2])
        merged_all = merge_all([first, second, third])
        self.assertEqual(merged_all.to_list(), values)
        self.assertTrue(merged_all.is_sorted())

    def test_merge_accepts_plain_iterables(self) -> None:
        merged = merge_adjacent([5, 1, 5], [4, 2])
        self.assertEqual(merged.to_list(), [1, 2, 4, 5, 5])


class ResourceGateTests(unittest.TestCase):
    def test_representative_workload_meets_compression_and_workset(self) -> None:
        rng = random.Random(20261210)
        count = 200_000
        values = sorted(rng.randrange(1 << 32) for _ in range(count))
        table = EliasFano.build(values)

        raw_size = count * 8
        self.assertLessEqual(table.encoded_size, raw_size * 0.5)
        self.assertLessEqual(
            table.rank_directory_size,
            table.encoded_size * 0.20,
        )
        for value in values[::37]:
            self.assertTrue(table.contains(value))


if __name__ == "__main__":
    unittest.main(verbosity=2)
