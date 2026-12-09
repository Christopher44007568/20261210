from __future__ import annotations

import unittest

from paircorr import CorrelationAccumulator, run_shards
from paircorr.benchmark import make_rows


class TestMultiWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.names = [f"w{i}" for i in range(5)]
        cls.rows = make_rows(5, 600, seed=31, missing_fraction=0.2)
        cls.full = CorrelationAccumulator(cls.names).update_batch(cls.rows).report()

    def test_sequential_workers1(self):
        rep = run_shards(self.rows, self.names, workers=1)
        for i in range(5):
            for j in range(5):
                self.assertEqual(rep.counts[i][j], self.full.counts[i][j])

    def test_process_pool_workers_2_and_4(self):
        for workers, shards in ((2, 4), (4, 8)):
            rep = run_shards(self.rows, self.names, workers=workers, shard_count=shards)
            self.assertEqual(rep.backend, "native")
            for i in range(5):
                for j in range(5):
                    self.assertEqual(rep.counts[i][j], self.full.counts[i][j], (workers, i, j))
            for i in range(5):
                for j in range(i + 1, 5):
                    self.assertLess(
                        abs(rep.correlations[i][j] - self.full.correlations[i][j]),
                        1e-10, (workers, i, j),
                    )

    def test_worker_dict_rows(self):
        names3 = self.names[:3]
        dict_rows = [dict(zip(names3, row[:3])) for row in self.rows]
        rep = run_shards(dict_rows, names3, workers=2, shard_count=4)
        seq = CorrelationAccumulator(names3).update_batch(
            [[row[0], row[1], row[2]] for row in self.rows]
        ).report()
        self.assertEqual(len(rep.variables), 3)
        for i in range(3):
            for j in range(3):
                self.assertEqual(rep.counts[i][j], seq.counts[i][j])
                if i != j:
                    self.assertLess(abs(rep.correlations[i][j] - seq.correlations[i][j]), 1e-10)


if __name__ == "__main__":
    unittest.main()
