from __future__ import annotations

import itertools
import random
import unittest

from paircorr import CorrelationAccumulator, merge_accumulators, split_shards
from paircorr.benchmark import make_rows


class TestOrderInvariance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = random.Random(2026)
        cls.names = ["alpha", "beta", "gamma", "delta"]
        cls.rows = [
            [rng.gauss(0, 2) if rng.random() > 0.18 else None for _ in range(4)]
            for _ in range(400)
        ]
        cls.base = CorrelationAccumulator(cls.names).update_batch(cls.rows).report()

    def test_all_column_permutations_by_name(self):
        for perm in itertools.permutations(range(4)):
            perm_names = [self.names[k] for k in perm]
            perm_rows = [[row[k] for k in perm] for row in self.rows]
            rep = CorrelationAccumulator(perm_names).update_batch(perm_rows).report()
            for name_i in self.names:
                for name_j in self.names:
                    a = self.base.pair(name_i, name_j)
                    b = rep.pair(name_i, name_j)
                    self.assertEqual(a.n, b.n, perm)
                    self.assertEqual(a.status, b.status, perm)
                    if a.correlation is None:
                        self.assertIsNone(b.correlation)
                    else:
                        self.assertLess(abs(a.correlation - b.correlation), 1e-12, perm)

    def test_row_arrival_orders(self):
        for seed in range(6):
            shuffled = self.rows[:]
            random.Random(seed).shuffle(shuffled)
            rep = CorrelationAccumulator(self.names).update_batch(shuffled).report()
            for i in range(4):
                for j in range(i + 1, 4):
                    a = self.base.pair(self.names[i], self.names[j])
                    b = rep.pair(self.names[i], self.names[j])
                    self.assertEqual(a.n, b.n)
                    self.assertLess(abs(a.correlation - b.correlation), 1e-12)

    def test_reverse_order(self):
        rep = CorrelationAccumulator(self.names).update_batch(list(reversed(self.rows))).report()
        for i in range(4):
            for j in range(i + 1, 4):
                a = self.base.pair(self.names[i], self.names[j])
                b = rep.pair(self.names[i], self.names[j])
                self.assertLess(abs(a.correlation - b.correlation), 1e-12)


class TestShardingAndMerge(unittest.TestCase):
    def setUp(self):
        self.names = [f"m{i}" for i in range(6)]
        self.rows = make_rows(6, 900, seed=77, missing_fraction=0.25)
        self.full = CorrelationAccumulator(self.names).update_batch(self.rows).report()

    def assert_same_as_full(self, rep, tol=1e-10):
        for i in range(6):
            for j in range(6):
                self.assertEqual(rep.counts[i][j], self.full.counts[i][j])
        for i in range(6):
            for j in range(i + 1, 6):
                a = self.full.correlations[i][j]
                b = rep.correlations[i][j]
                if a is None:
                    self.assertIsNone(b)
                else:
                    self.assertLess(abs(a - b), tol)

    def test_split_shards_contiguous(self):
        shards = split_shards(self.rows, 4)
        self.assertEqual(sum(len(s) for s in shards), len(self.rows))
        self.assertEqual([len(s) for s in shards], [225, 225, 225, 225])

    def test_contiguous_merge(self):
        shards = split_shards(self.rows, 5)
        merged = CorrelationAccumulator(self.names)
        for shard_rows in shards:
            merged.merge(CorrelationAccumulator(self.names).update_batch(shard_rows))
        self.assert_same_as_full(merged.report())

    def test_round_robin_merge_and_reverse_order(self):
        chunks = [self.rows[k::4] for k in range(4)]
        merged = CorrelationAccumulator(self.names)
        for chunk in reversed(chunks):
            merged.merge(CorrelationAccumulator(self.names).update_batch(chunk))
        self.assert_same_as_full(merged.report())

    def test_bytes_snapshot_merge(self):
        shards = split_shards(self.rows, 8)
        accs = []
        for chunk in shards:
            shard = CorrelationAccumulator(self.names).update_batch(chunk)
            accs.append(CorrelationAccumulator.from_bytes(shard.to_bytes(), variables=self.names))
        merged = merge_accumulators(accs, variables=self.names)
        self.assert_same_as_full(merged.report())

    def test_merge_rejects_dimension_mismatch(self):
        a = CorrelationAccumulator(n_variables=3)
        b = CorrelationAccumulator(n_variables=4)
        with self.assertRaises(ValueError):
            a.merge(b)

    def test_merge_accumulators_empty_raises(self):
        with self.assertRaises(ValueError):
            merge_accumulators([])

    def test_python_backend_merge(self):
        shards = split_shards(self.rows, 3)
        merged = CorrelationAccumulator(self.names, backend="python")
        for chunk in shards:
            shard = CorrelationAccumulator(self.names, backend="python").update_batch(chunk)
            merged.merge(shard)
        self.assert_same_as_full(merged.report(), tol=1e-12)


if __name__ == "__main__":
    unittest.main()
