from __future__ import annotations

import random
import unittest

from paircorr import CorrelationAccumulator
from paircorr.reference import decimal_pair_reference, relative_error


def seeded_dataset(seed, v, n, missing_frac=0.2, scale=False):
    rng = random.Random(seed)
    rows = []
    for t in range(n):
        common = rng.gauss(0.0, 1.0)
        row = []
        for i in range(v):
            if rng.random() < missing_frac:
                row.append(None)
                continue
            if scale:
                regime = t // max(1, n // 3)
                base = (1e12, 1e6, 1.0)[regime % 3]
                spread = (1.0, 1e-3, 0.01)[regime % 3]
                value = base + spread * (common + rng.gauss(0, 0.5) + 0.1 * i)
            else:
                value = (1.0 if seed % 2 else 100.0) * (common + 0.5 * rng.gauss(0, 1) + 0.2 * i)
            row.append(value)
        rows.append(row)
    return rows


class TestAgainstDecimalOracle(unittest.TestCase):
    def assert_matches_oracle(self, rows, names, backend, rel_tol=1e-8):
        rep = CorrelationAccumulator(names, backend=backend).update_batch(rows).report()
        v = len(names)
        for i in range(v):
            for j in range(i + 1, v):
                ref = decimal_pair_reference(rows, i, j)
                got_n = rep.counts[i][j]
                self.assertEqual(got_n, ref.n, f"n mismatch {i},{j} backend={backend}")
                self.assertEqual(rep.statuses[i][j], ref.status, f"status {i},{j}")
                if ref.correlation is None:
                    self.assertIsNone(rep.correlations[i][j])
                else:
                    got = rep.correlations[i][j]
                    self.assertIsNotNone(got)
                    metric = relative_error(got, ref.correlation, floor=1e-10)
                    self.assertLessEqual(
                        metric, rel_tol,
                        f"rel err {metric} at {i},{j} backend={backend} "
                        f"got={got!r} ref={ref.correlation!r}",
                    )
                    if abs(ref.correlation) >= 1e-6:
                        self.assertLessEqual(
                            abs(got - ref.correlation) / abs(ref.correlation), rel_tol
                        )

    def test_dense_random_native_and_python(self):
        rows = seeded_dataset(11, 6, 600, missing_frac=0.0)
        names = [f"v{i}" for i in range(6)]
        self.assert_matches_oracle(rows, names, "native")
        self.assert_matches_oracle(rows, names, "python")

    def test_mcar_missing(self):
        rows = seeded_dataset(22, 8, 900, missing_frac=0.35)
        names = [f"v{i}" for i in range(8)]
        self.assert_matches_oracle(rows, names, "native")
        self.assert_matches_oracle(rows, names, "python")

    def test_adversarial_scale_regimes(self):
        rows = seeded_dataset(33, 5, 1200, missing_frac=0.15, scale=True)
        names = [f"s{i}" for i in range(5)]
        self.assert_matches_oracle(rows, names, "native")
        self.assert_matches_oracle(rows, names, "python")

    def test_sparse_pairs_still_exact_counts(self):
        rows = seeded_dataset(44, 10, 400, missing_frac=0.6)
        names = [f"q{i}" for i in range(10)]
        rep = CorrelationAccumulator(names).update_batch(rows).report()
        for i in range(10):
            for j in range(i + 1, 10):
                ref = decimal_pair_reference(rows, i, j)
                self.assertEqual(rep.counts[i][j], ref.n)

    def test_native_python_parity(self):
        rows = seeded_dataset(55, 7, 800, missing_frac=0.25)
        names = [f"p{i}" for i in range(7)]
        rn = CorrelationAccumulator(names, backend="native").update_batch(rows).report()
        rp = CorrelationAccumulator(names, backend="python").update_batch(rows).report()
        for i in range(7):
            for j in range(i + 1, 7):
                self.assertEqual(rn.counts[i][j], rp.counts[i][j])
                a, b = rn.correlations[i][j], rp.correlations[i][j]
                if a is None or b is None:
                    self.assertIs(a, b)
                else:
                    self.assertLess(abs(a - b), 1e-12)


if __name__ == "__main__":
    unittest.main()
