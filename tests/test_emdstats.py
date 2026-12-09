#!/usr/bin/env python3
"""Unit and parity tests for emdstats.

Runs under both ``python3 tests/test_emdstats.py`` (stdlib only) and
``pytest``.  The heavy randomized fuzz, p99 latency and memory-budget gates
live in ``acceptance.py``.
"""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import emdstats as emd  # noqa: E402
from emdstats import Distribution, EMDStats, EMDResult  # noqa: E402


def reference_w1(values_a, values_b, weights_a=None, weights_b=None):
    """Independent CDF-sweep reference built with Counter + fsum."""
    def measure(values, weights):
        bucket: Counter = Counter()
        if weights is None:
            for value in values:
                bucket[float(value)] += 1.0
            total = float(len(values))
        else:
            for value, weight in zip(values, weights):
                weight = float(weight)
                if weight == 0.0:
                    continue
                if weight < 0:
                    raise ValueError
                bucket[float(value)] += weight
            total = math.fsum(bucket.values())
        return {x: w / total for x, w in bucket.items()} if total else {}

    ma = measure(values_a, weights_a)
    mb = measure(values_b, weights_b)
    xs = sorted(set(ma) | set(mb))
    cdf_a = cdf_b = 0.0
    terms = []
    for index, x in enumerate(xs):
        cdf_a += ma.get(x, 0.0)
        cdf_b += mb.get(x, 0.0)
        if index + 1 < len(xs):
            terms.append(abs(cdf_a - cdf_b) * (xs[index + 1] - x))
    return math.fsum(terms)


class KnownAnswers(unittest.TestCase):
    def test_identical_is_zero(self):
        self.assertEqual(float(emd.emd([1, 2, 3, 3], [1, 2, 3, 3])), 0.0)
        self.assertEqual(float(Distribution([0.0, 1.0]).emd(Distribution([0.0, 1.0]))), 0.0)

    def test_single_points(self):
        self.assertAlmostEqual(float(emd.emd([0], [1])), 1.0, places=12)
        self.assertAlmostEqual(float(emd.emd([-5], [5])), 10.0, places=12)

    def test_classic_two_points(self):
        # A = {0,100} uniform vs B = {1}: normalized W1 = 50.
        self.assertAlmostEqual(float(emd.emd([0, 100], [1])), 50.0, places=10)

    def test_endpoint_mass_trap(self):
        # Means are both exactly 1, but 0.1% mass at 1000 must move 999 units.
        a = [0] * 999 + [1000]
        b = [1] * 1000
        result = emd.emd(a, b)
        self.assertAlmostEqual(float(result), 1.998, places=9)
        self.assertGreater(float(result), 1.0)  # a mean-only check would say ~0
        dist_a = Distribution(a)
        self.assertEqual(dist_a.endpoint_mass, (999.0, 1.0))
        merged = emd.merge_all(
            Distribution.from_shard(a, i, 4) for i in range(4)
        )
        self.assertEqual(merged.endpoint_mass, (999.0, 1.0))
        self.assertEqual(merged.total_mass, 1000.0)

    def test_basic_matches_reference(self):
        cases = [
            ([0, 1, 1, 2], [0.5, 1.5, 2.5]),
            ([1, 2, 3], [4, 5, 6]),
            ([0, 0, 0], [0, 0, 1]),
        ]
        for a, b in cases:
            with self.subTest(a=a, b=b):
                got = float(emd.emd(a, b))
                want = reference_w1(a, b)
                self.assertLess(abs(got - want) / max(want, 1e-300), 1e-12)

    def test_result_is_float_subclass_with_diagnostics(self):
        result = emd.emd([0, 1], [1, 2])
        self.assertIsInstance(result, float)
        self.assertEqual(result.status, "ok")
        self.assertTrue(result.defined)
        self.assertEqual(result.support_a, 2)
        self.assertEqual(result.support_b, 2)
        payload = result.to_dict()
        self.assertIn("distance", payload)
        self.assertEqual(json.loads(json.dumps(payload))["distance"], float(result))


class DuplicatesAndZeroMass(unittest.TestCase):
    def test_duplicates_aggregate(self):
        dist = Distribution([1, 1, 1, 2, 2, 3])
        self.assertEqual(len(dist), 3)
        self.assertEqual(list(dist.xs), [1.0, 2.0, 3.0])
        self.assertEqual(list(dist.ws), [3.0, 2.0, 1.0])
        self.assertEqual(dist.total_mass, 6.0)

    def test_int_and_float_same_coordinate(self):
        dist = Distribution([1, 1.0, 1.0])
        self.assertEqual(len(dist), 1)
        self.assertEqual(list(dist.ws), [3.0])

    def test_zero_weight_is_not_sample(self):
        dist = Distribution([0, 1, 2], weights=[1, 0, 1])
        self.assertEqual(len(dist), 2)
        self.assertEqual(list(dist.xs), [0.0, 2.0])
        self.assertEqual(dist.dropped_zero_mass, 1)
        self.assertEqual(dist.observation_count, 3)
        self.assertEqual(float(dist.emd(Distribution([0, 2]))), 0.0)

    def test_all_zero_weights_is_empty(self):
        dist = Distribution([1, 2, 3], weights=[0, 0.0, -0.0])
        self.assertEqual(len(dist), 0)
        self.assertEqual(dist.total_mass, 0.0)
        self.assertEqual(dist.dropped_zero_mass, 3)
        result = dist.emd(Distribution([1, 2, 3]))
        self.assertEqual(result.status, "one_empty")
        self.assertFalse(result.defined)

    def test_negative_weight_rejected(self):
        with self.assertRaises(ValueError):
            Distribution([1, 2], weights=[1.0, -0.1])

    def test_non_finite_rejected(self):
        with self.assertRaises(ValueError):
            Distribution([1, float("nan")])
        with self.assertRaises(ValueError):
            Distribution([1, float("inf")])

    def test_length_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            Distribution([1, 2], weights=[1])


class EmptyDistributions(unittest.TestCase):
    def test_both_empty(self):
        result = emd.emd([], [])
        self.assertEqual(float(result), 0.0)
        self.assertEqual(result.status, "both_empty")
        self.assertFalse(result.defined)

    def test_one_empty_matches_reference_convention(self):
        for nonempty in ([1, 2, 3], [0, 100], [5]):
            with self.subTest(nonempty=nonempty):
                got = float(emd.emd([], nonempty))
                want = reference_w1([], nonempty)
                self.assertAlmostEqual(got, want, places=12)
                self.assertEqual(emd.emd(nonempty, []).status, "one_empty")

    def test_empty_merge_neutral(self):
        dist = Distribution([1, 2, 3])
        self.assertEqual(Distribution.empty().merge(dist), dist)
        self.assertEqual(dist.merge(Distribution.empty()), dist)
        self.assertEqual(emd.merge_all([Distribution.empty(), dist, Distribution.empty()]), dist)


class RandomParity(unittest.TestCase):
    def test_random_against_reference(self):
        rng = random.Random(20261210)
        generators = [
            lambda: [rng.gauss(0, 1) for _ in range(rng.randint(1, 400))],
            lambda: [rng.uniform(-100, 100) for _ in range(rng.randint(1, 400))],
            lambda: [rng.randint(0, 20) for _ in range(rng.randint(1, 500))],
            lambda: [math.exp(rng.gauss(0, 2)) for _ in range(rng.randint(1, 300))],
            lambda: [rng.gauss(0, 1e6) for _ in range(rng.randint(1, 300))],
        ]
        max_rel = 0.0
        for case in range(60):
            a = generators[case % len(generators)]()
            b = generators[(case + 2) % len(generators)]()
            weighted = case % 3 == 0
            wa = [rng.random() * 5 + 0.2 for _ in a] if weighted else None
            wb = [rng.random() * 5 + 0.2 for _ in b] if weighted else None
            if case % 7 == 0 and wa is not None:
                wa[rng.randrange(len(wa))] = 0.0
            got = float(emd.emd(a, b, weights_a=wa, weights_b=wb))
            want = reference_w1(a, b, wa, wb)
            if want > 1e-9:
                max_rel = max(max_rel, abs(got - want) / want)
            else:
                self.assertLess(abs(got - want), 1e-9)
        self.assertLess(max_rel, 1e-10, f"max relative error {max_rel}")

    def test_native_and_python_agree(self):
        if emd.engine_name() != "native-c":
            self.skipTest("native library not loaded")
        rng = random.Random(99)
        a = [rng.gauss(0, 3) for _ in range(3000)]
        b = [rng.gauss(0.2, 3) for _ in range(3000)]
        native = float(emd.emd(a, b, engine="native"))
        pure = float(emd.exact_emd(a, b))
        self.assertLess(abs(native - pure) / max(pure, 1e-300), 1e-12)

    def test_raw_mode_parity(self):
        rng = random.Random(5)
        a = [rng.gauss(0, 4) for _ in range(500)]
        b = [rng.gauss(0.5, 4) for _ in range(700)]
        got = float(emd.emd(a, b, normalize=False, engine="python"))
        # Raw reference: same sweep with unit masses and no normalization.
        ca, cb = Counter(a), Counter(b)
        xs = sorted(set(ca) | set(cb))
        cA = cB = 0.0
        total = 0.0
        for i, x in enumerate(xs):
            cA += ca.get(x, 0)
            cB += cb.get(x, 0)
            if i + 1 < len(xs):
                total += abs(cA - cB) * (xs[i + 1] - x)
        self.assertAlmostEqual(got, total, places=9)


class ShardingAndOrder(unittest.TestCase):
    def test_shard_range_partition(self):
        self.assertEqual([emd.shard_range(10, i, 3) for i in range(3)],
                         [(0, 4), (4, 7), (7, 10)])
        self.assertEqual(emd.shard_range(2, 0, 5), (0, 1))
        self.assertEqual(emd.shard_range(2, 4, 5), (2, 2))
        with self.assertRaises(ValueError):
            emd.shard_range(10, 3, 3)
        cfg = emd.ShardConfig(2, 4)
        self.assertEqual((cfg.shard_id, cfg.num_shards), (2, 4))
        with self.assertRaises(ValueError):
            emd.ShardConfig(4, 4)

    def test_partition_helpers(self):
        data = list(range(10))
        shards = emd.partition_shards(data, num_shards=3)
        self.assertEqual([v for shard in shards for v in shard], data)
        chunks = emd.partition_shards(data, shard_size=4)
        self.assertEqual([len(c) for c in chunks], [4, 4, 2])
        self.assertEqual([v for c in emd.iter_shards(data, 3) for v in c], data)

    def test_from_shard_tags_and_slice(self):
        data = [10, 20, 30, 40, 50]
        shard0 = Distribution.from_shard(data, 0, 2)
        self.assertEqual(list(shard0.xs), [10.0, 20.0, 30.0])
        shard = Distribution.from_shard(data, 1, 2)
        self.assertEqual(shard.shard_id, 1)
        self.assertEqual(shard.num_shards, 2)
        self.assertEqual(list(shard.xs), [40.0, 50.0])

    def test_merge_order_bitwise_canonical(self):
        rng = random.Random(31)
        data_a = [rng.gauss(0, 8) for _ in range(3000)]
        data_b = [rng.gauss(1, 8) for _ in range(3000)]
        shards_a = [Distribution.from_shard(data_a, i, 6) for i in range(6)]
        shards_b = [Distribution.from_shard(data_b, i, 6) for i in range(6)]
        permutations = [
            list(range(6)),
            list(reversed(range(6))),
            [0, 2, 4, 1, 3, 5],
            [5, 3, 1, 4, 2, 0],
        ]
        canonical = None
        for order in permutations:
            ma = emd.merge_all([shards_a[i] for i in order])
            mb = emd.merge_all([shards_b[i] for i in order])
            value = float(ma.emd(mb))
            if canonical is None:
                canonical = (ma, mb, value)
            else:
                self.assertEqual(list(ma.xs), list(canonical[0].xs))
                self.assertEqual(list(ma.ws), list(canonical[0].ws))
                self.assertEqual(list(mb.ws), list(canonical[1].ws))
                self.assertEqual(value, canonical[2])
        full = float(emd.emd(data_a, data_b))
        self.assertLess(abs(canonical[2] - full) / full, 1e-12)

    def test_pairwise_fold_orders_close(self):
        rng = random.Random(41)
        shards = [Distribution([rng.gauss(0, 1) for _ in range(500)]) for _ in range(8)]

        def fold(order):
            acc = Distribution.empty()
            for i in order:
                acc = acc.merge(shards[i])
            return acc

        orders = [list(range(8)), list(reversed(range(8))), [3, 7, 1, 5, 0, 6, 2, 4]]
        results = [fold(o) for o in orders]
        ref = emd.merge_all(shards)
        for merged in results:
            self.assertEqual(list(merged.xs), list(ref.xs))
            for w1, w2 in zip(merged.ws, ref.ws):
                self.assertAlmostEqual(w1, w2, places=12)

    def test_sharded_emd_helper_matches_bulk(self):
        rng = random.Random(2026)
        a = [rng.gauss(0, 5) for _ in range(4000)]
        b = [rng.gauss(0.4, 5) for _ in range(4000)]
        bulk = float(emd.emd(a, b))
        for kwargs in ({"num_shards": 7}, {"shard_size": 333}, {"num_shards": 1}):
            with self.subTest(kwargs=kwargs):
                value = float(emd.sharded_emd(a, b, **kwargs))
                self.assertLess(abs(value - bulk) / bulk, 1e-12)

    def test_sharded_emd_with_weights(self):
        a = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
        b = [0.5, 1.5, 2.5, 3.5, 4.5]
        wa = [1.0, 1.0, 0.0, 2.0, 1.0, 1.0]
        wb = [1.0, 1.0, 1.0, 1.0, 1.0]
        bulk = float(emd.emd(a, b, weights_a=wa, weights_b=wb))
        sharded = float(emd.sharded_emd(
            a, b, num_shards=3, weights_a=wa, weights_b=wb))
        self.assertLess(abs(sharded - bulk) / max(bulk, 1e-300), 1e-12)


class ContinuousUpdates(unittest.TestCase):
    def test_chunked_updates_match_bulk(self):
        rng = random.Random(77)
        data = [rng.gauss(0, 5) for _ in range(5000)]
        bulk = Distribution(data)
        streamed = Distribution.empty()
        for start in range(0, len(data), 37):
            streamed.update(data[start:start + 37])
        self.assertEqual(list(streamed.xs), list(bulk.xs))
        for w1, w2 in zip(streamed.ws, bulk.ws):
            self.assertAlmostEqual(w1, w2, places=12)
        self.assertEqual(streamed.total_mass, bulk.total_mass)

    def test_duplicate_heavy_updates_do_not_grow_support(self):
        dist = Distribution.empty()
        for _ in range(50):
            dist.update([0, 1, 2, 2, 3])
        self.assertEqual(len(dist), 4)
        self.assertEqual(dist.total_mass, 250.0)

    def test_tracker_streaming_and_merge(self):
        rng = random.Random(88)
        a1 = [rng.gauss(0, 1) for _ in range(800)]
        a2 = [rng.gauss(0, 1) for _ in range(800)]
        b1 = [rng.gauss(0.4, 1) for _ in range(900)]
        b2 = [rng.gauss(0.4, 1) for _ in range(700)]
        tracker = EMDStats()
        tracker.add_a(a1).add_a(a2)
        tracker.add_b(b1)
        tracker.push_b(b2)
        expected = float(emd.emd(a1 + a2, b1 + b2))
        self.assertLess(abs(float(tracker.distance()) - expected) / expected, 1e-12)

        shard_one = EMDStats().add_a(a1).add_b(b1)
        shard_two = EMDStats().add_a(a2).add_b(b2)
        merged_tracker = shard_one.merge(shard_two)
        self.assertLess(abs(float(merged_tracker.distance()) - expected) / expected, 1e-12)
        canonical_reversed = EMDStats.merge_all([shard_two, shard_one])
        canonical_forward = EMDStats.merge_all([shard_one, shard_two])
        self.assertEqual(float(canonical_reversed.distance()),
                         float(canonical_forward.distance()))
        self.assertLess(abs(float(canonical_forward.distance()) - expected) / expected, 1e-12)


class SerializationAndIO(unittest.TestCase):
    def test_distribution_json_roundtrip(self):
        dist = Distribution([0, 1, 1, 2], weights=[1.0, 2.0, 3.0, 4.0],
                            shard_id=2, num_shards=5, name="a")
        restored = Distribution.from_json(dist.to_json())
        self.assertEqual(restored, dist)
        self.assertEqual(restored.shard_id, 2)
        self.assertEqual(restored.num_shards, 5)

    def test_tracker_dict_roundtrip(self):
        tracker = EMDStats(shard_id=0, num_shards=2)
        tracker.add_a([1, 2, 3])
        tracker.add_b([2, 3, 4])
        restored = EMDStats.from_dict(json.loads(tracker.to_json()))
        self.assertEqual(restored.a, tracker.a)
        self.assertEqual(restored.b, tracker.b)
        self.assertAlmostEqual(float(restored.distance()), float(tracker.distance()), places=14)

    def test_cli_distance_and_merge(self):
        with temp_dir() as tmp:
            a = tmp / "a.csv"
            b = tmp / "b.txt"
            a.write_text("value,weight\n0,1\n1,1\n1,1\n2,1\n", encoding="utf-8")
            b.write_text("0.5 1.5 2.5\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "emdstats", "distance", str(a), str(b)],
                cwd=ROOT, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertAlmostEqual(payload["distance"],
                                  reference_w1([0, 1, 1, 2], [0.5, 1.5, 2.5]), places=12)
            self.assertEqual(payload["status"], "ok")

            s1 = tmp / "s1.json"
            s2 = tmp / "s2.json"
            s1.write_text(Distribution([0, 1], shard_id=0, num_shards=2).to_json(), encoding="utf-8")
            s2.write_text(Distribution([1, 2], shard_id=1, num_shards=2).to_json(), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "emdstats", "merge", str(s1), str(s2)],
                cwd=ROOT, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            merged = json.loads(proc.stdout)
            self.assertEqual(merged["xs"], [0.0, 1.0, 2.0])
            self.assertEqual(merged["ws"], [1.0, 2.0, 1.0])

    def test_cli_forced_python_engine(self):
        env = dict(os.environ, EMDSTATS_NO_NATIVE="1")
        with temp_dir() as tmp:
            a = tmp / "a.json"
            b = tmp / "b.json"
            a.write_text(json.dumps([0, 1, 2]), encoding="utf-8")
            b.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "emdstats", "distance", str(a), str(b), "--engine", "python"],
                cwd=ROOT, capture_output=True, text=True, env=env, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["engine"], "python")
            self.assertAlmostEqual(payload["distance"], reference_w1([0, 1, 2], [1, 2, 3]), places=12)


class MemoryAndTail(unittest.TestCase):
    def test_summary_slot_ratio(self):
        true_support = 5000
        data = [rng_value(i) for i in range(200000)]
        dist = Distribution(data)
        self.assertEqual(len(dist), true_support)
        ratio = dist.memory_slots() / true_support
        self.assertLessEqual(ratio, 1.3)
        self.assertLess(dist.memory_bytes(), 200 * true_support)

    def test_tail_quantiles_retained(self):
        dist = Distribution([0] * 1000 + [10**9])
        self.assertEqual(dist.quantile(0.0), 0.0)
        self.assertEqual(dist.quantile(1.0), 10**9)
        # The tail atom carries 1/1001 of the mass; q above that reaches it.
        self.assertEqual(dist.quantile(0.9995), 10**9)
        self.assertEqual(dist.max_value, 10**9)
        trap = Distribution([0] * 999 + [1000])
        self.assertEqual(trap.quantile(0.9999), 1000.0)
        self.assertEqual(trap.endpoint_mass, (999.0, 1.0))

    def test_different_scales_not_mixed(self):
        rng = random.Random(123)
        small = [rng.gauss(0, 1) for _ in range(2000)]
        huge = [rng.gauss(0, 1e9) for _ in range(2000)]
        result = emd.emd(small, huge)
        want = reference_w1(small, huge)
        self.assertLess(abs(float(result) - want) / want, 1e-10)
        self.assertGreater(float(result), 1e8)  # scale is preserved, not normalized away


class temp_dir:
    def __init__(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name)

    def __enter__(self):
        return self.path

    def __exit__(self, *exc):
        self._tmp.cleanup()


def rng_value(index: int) -> int:
    # Deterministic repeated values over exactly 5000 support points.
    return (index * 7919) % 5000


if __name__ == "__main__":
    unittest.main(verbosity=2)
