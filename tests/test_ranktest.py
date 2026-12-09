import math
import random
import unittest

from ranktest import MannWhitneyStream, RankTestError, mannwhitneyu
from ranktest.api import _exact_ci_index
from tests.batch_reference import batch_mannwhitney


def shard_stream(blocks, engine, **kw):
    stream = MannWhitneyStream(engine=engine, **kw)
    for xb, yb in blocks:
        stream.add_block(xb, yb)
    return stream.result()


def make_blocks(x, y, k, seed):
    rng = random.Random(seed)
    idx_x = list(range(len(x)))
    idx_y = list(range(len(y)))
    rng.shuffle(idx_x)
    rng.shuffle(idx_y)
    blocks = [([], []) for _ in range(k)]
    for i, ix in enumerate(idx_x):
        blocks[i % k][0].append(x[ix])
    for i, iy in enumerate(idx_y):
        blocks[i % k][1].append(y[iy])
    return blocks


COMPARE_FIELDS = ("u_x", "u_y", "rank_sum_x", "n1", "n0", "n_missing",
                  "method", "pvalue", "z", "reject", "estimate", "ci_low",
                  "ci_high", "has_ties", "tie_term", "degenerate")


class ConsistencyTests(unittest.TestCase):
    def assert_matches_batch(self, result, ref, exact_nans=False):
        for f in COMPARE_FIELDS:
            got, want = getattr(result, f), ref[f]
            if isinstance(want, float) and math.isnan(want):
                self.assertTrue(math.isnan(got), f)
            elif isinstance(want, float):
                self.assertAlmostEqual(got, want, places=12, msg=f)
            else:
                self.assertEqual(got, want, f)

    def _case(self, x, y, seed=0, engines=("c", "python"), **kw):
        ref = batch_mannwhitney(x, y, **kw)
        for engine in engines:
            one = mannwhitneyu(x, y, engine=engine, **kw)
            self.assert_matches_batch(one, ref)
            for k in (1, 2, 3, 7):
                blocks = make_blocks(x, y, k, seed + k)
                res = shard_stream(blocks, engine, **kw)
                self.assert_matches_batch(res, ref)
                order = list(reversed(blocks))
                res2 = shard_stream(order, engine, **kw)
                for f in ("u_x", "pvalue", "reject", "ci_low", "ci_high"):
                    a, b = getattr(res, f), getattr(res2, f)
                    if isinstance(a, float) and math.isnan(a):
                        self.assertTrue(math.isnan(b), f)
                    else:
                        self.assertEqual(a, b, f)

    def test_no_ties_small_exact(self):
        rng = random.Random(1)
        for _ in range(20):
            x = [rng.randint(0, 1000) for _ in range(rng.randint(3, 12))]
            y = [rng.randint(0, 1000) + rng.choice([-500, 500])
                 for _ in range(rng.randint(3, 12))]
            if len(set(x + y)) == len(x) + len(y):
                self._case(x, y)

    def test_heavy_ties(self):
        rng = random.Random(2)
        x = [rng.choice([0, 1, 2, 2, 3]) for _ in range(60)]
        y = [rng.choice([1, 2, 2, 3, 4]) for _ in range(55)]
        self._case(x, y)
        self._case(x, y, alternative="greater")
        self._case(x, y, alternative="less")
        self._case(x, y, use_continuity=False)
        self._case(x, y, alpha=0.01, conf_level=0.99)

    def test_missing_values(self):
        x = [1.0, float("nan"), 3.0, None, 5.0, 7.0]
        y = [2.0, 4.0, float("nan"), 6.0, 8.0]
        self._case(x, y)
        stream = MannWhitneyStream(missing="raise")
        with self.assertRaises(RankTestError):
            stream.add_block([float("nan")], [1.0])

    def test_missing_not_zero(self):
        # Dropping NaN must differ from coercing it to zero.
        x = [float("nan"), float("nan"), 2.5]
        y = [1.0, 2.0, 3.0]
        res = mannwhitneyu(x, y)
        self.assertEqual(res.n_missing, 2)
        coerced = mannwhitneyu([1.5, 1.5, 2.5], y)
        self.assertNotEqual(res.u_x, coerced.u_x)

    def test_all_constant(self):
        x = [3, 3, 3, 3, 3]
        y = [3, 3, 3]
        ref = batch_mannwhitney(x, y)
        self.assertTrue(ref["degenerate"])
        for engine in ("c", "python"):
            for blocks in ([(x, y)], [([3, 3], [3, 3]), ([3, 3, 3], [3])]):
                r = shard_stream(blocks, engine)
                self.assertTrue(r.degenerate)
                self.assertTrue(math.isnan(r.pvalue))
                self.assertIsNone(r.reject)
                self.assertTrue(math.isnan(r.ci_low))
                self.assertTrue(math.isnan(r.ci_high))
                self.assertEqual(r.u_x, ref["u_x"])

    def test_single_observation_group(self):
        for x, y in (([1.0], [1.0, 2.0, 3.0]),
                     ([1.0, 2.0, 3.0], [5.0]),
                     ([2.0], [2.0])):
            self._case(x, y)

    def test_empty_group_rejected(self):
        stream = MannWhitneyStream()
        stream.add_block([], [1.0, 2.0])
        with self.assertRaises(RankTestError):
            stream.result()
        stream = MannWhitneyStream()
        stream.add_block([float("nan"), None], [1.0])
        with self.assertRaises(RankTestError):
            stream.result()

    def test_empty_input_rejected(self):
        stream = MannWhitneyStream()
        with self.assertRaises(RankTestError):
            stream.result()

    def test_large_asymptotic(self):
        rng = random.Random(7)
        x = [rng.gauss(1.0, 2.0) for _ in range(400)]
        y = [rng.gauss(0.0, 2.0) for _ in range(350)]
        self._case(x, y)

    def test_long_input_chunked(self):
        rng = random.Random(11)
        x = [rng.randint(0, 50) for _ in range(2000)]
        y = [rng.randint(0, 50) for _ in range(1800)]
        blocks = make_blocks(x, y, 25, 99)
        ref = batch_mannwhitney(x, y)
        for engine in ("c", "python"):
            res = shard_stream(blocks, engine)
            self.assert_matches_batch(res, ref)

    def test_hl_estimator_explicit(self):
        x = [1.0, 3.0, 5.0]
        y = [2.0, 4.0]
        diffs = sorted(a - b for a in x for b in y)
        r = mannwhitneyu(x, y, exact=True)
        median = (diffs[2] + diffs[3]) / 2
        self.assertAlmostEqual(r.estimate, median, places=12)

    def test_exact_ci_index_known(self):
        # R wilcox.test conventions: n=10 -> interval order 3..22 (k=2);
        # n=20 -> order 24..76 (k=23).
        self.assertEqual(_exact_ci_index(5, 5, 0.025), 2)
        self.assertEqual(_exact_ci_index(10, 10, 0.025), 23)
        # Too small for any exact 95% interval (n1*n0 < critical mass).
        self.assertEqual(_exact_ci_index(2, 2, 0.025), -1)

    def test_engine_equivalence(self):
        rng = random.Random(3)
        x = [rng.choice([1, 1, 2, 3, 5]) for _ in range(40)]
        y = [rng.choice([0, 2, 2, 4]) for _ in range(35)]
        blocks = make_blocks(x, y, 4, 5)
        rc = shard_stream(blocks, "c")
        rp = shard_stream(blocks, "python")
        for f in COMPARE_FIELDS:
            a, b = getattr(rc, f), getattr(rp, f)
            if isinstance(a, float):
                if math.isnan(a):
                    self.assertTrue(math.isnan(b), f)
                else:
                    self.assertAlmostEqual(a, b, places=12, msg=f)
            else:
                self.assertEqual(a, b, f)

    def test_continuity_correction_direction(self):
        x = [1, 2, 3, 4]
        y = [5, 6, 7, 8]
        r_cc = mannwhitneyu(x, y, exact=False)
        r_no = mannwhitneyu(x, y, exact=False, use_continuity=False)
        self.assertNotEqual(r_cc.pvalue, r_no.pvalue)
        self.assertGreater(r_cc.pvalue, r_no.pvalue)

    def test_one_sided_direction(self):
        x = [6, 7, 8, 9, 10]
        y = [1, 2, 3, 4, 5]
        greater = mannwhitneyu(x, y, alternative="greater")
        less = mannwhitneyu(x, y, alternative="less")
        self.assertEqual(greater.method, "exact")
        self.assertAlmostEqual(greater.pvalue, 0.003968, places=5)
        self.assertTrue(greater.reject)
        self.assertAlmostEqual(less.pvalue, 1.0, places=9)
        self.assertFalse(less.reject)
        swapped = mannwhitneyu(y, x, alternative="greater")
        self.assertAlmostEqual(swapped.pvalue, 1.0, places=9)


if __name__ == "__main__":
    unittest.main()
