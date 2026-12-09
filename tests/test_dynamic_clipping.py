"""Unit tests for the dynamic gradient clipping module.

Run with:  python3 -m unittest discover -s tests -v
"""

import math
import unittest

from dynamic_clipping.communicator import SimulatedCommunicator
from dynamic_clipping.core import (
    DynamicThreshold,
    compute_scale,
    compute_shard_stats,
)
from dynamic_clipping.optimized import OptimizedClipper
from dynamic_clipping.reference import ReferenceClipper
from dynamic_clipping.workload import make_counterfactual, make_workload

BURST_STEPS = range(40, 45)


def small_workload(**kwargs):
    kwargs.setdefault("steps", 90)
    kwargs.setdefault("num_shards", 8)
    kwargs.setdefault("shard_elements", 200)
    kwargs.setdefault("burst_steps", BURST_STEPS)
    return make_workload(**kwargs)


def run(clipper_cls, workload, window=64, gamma=1.5):
    comm = SimulatedCommunicator(num_shards=len(workload[0]))
    clipper = clipper_cls(comm, window=window, gamma=gamma)
    params = [[1.0 - 0.01 * i for i in range(len(shard))]
              for shard in workload[0]]
    trajectory = []
    results = []
    for shards in workload:
        res = clipper.step(shards)
        for p_shard, g_shard in zip(params, res.clipped):
            for i in range(len(p_shard)):
                p_shard[i] -= 1e-3 * g_shard[i]
        trajectory.append([list(p) for p in params])
        results.append(res)
    return results, trajectory, comm


class TrajectoryTests(unittest.TestCase):
    def test_identical_trajectory_and_counts(self):
        workload = small_workload()
        ref_results, ref_traj, _ = run(ReferenceClipper, workload)
        opt_results, opt_traj, _ = run(OptimizedClipper, workload)
        for r_ref, r_opt in zip(ref_results, opt_results):
            self.assertEqual(r_ref.count, r_opt.count)
            self.assertEqual(r_ref.scale, r_opt.scale)
            self.assertEqual(r_ref.norm, r_opt.norm)
        for p_ref, p_opt in zip(ref_traj, opt_traj):
            for s_ref, s_opt in zip(p_ref, p_opt):
                self.assertEqual(s_ref, s_opt)  # bit-identical, <= 1e-6 met

    def test_effective_count_matches_manual(self):
        workload = small_workload(steps=5)
        results, _, _ = run(OptimizedClipper, workload)
        for res, shards in zip(results, workload):
            manual = sum(
                1 for shard in shards for x in shard
                if math.isfinite(x) and x != 0.0
            )
            self.assertEqual(res.count, manual)


class ForbiddenBehaviorTests(unittest.TestCase):
    def test_no_shard_skipped(self):
        workload = small_workload(steps=10)
        _, _, comm = run(OptimizedClipper, workload)
        self.assertEqual(len(comm.participation), 10)
        for name, step, ids in comm.participation:
            self.assertEqual(ids, tuple(range(8)),
                             "empty/zero shards must still participate")

    def test_outliers_clipped_not_deleted(self):
        workload = small_workload()
        results, _, _ = run(OptimizedClipper, workload)
        t = BURST_STEPS[0]
        res = results[t]
        original = workload[t][3]  # burst shard
        clipped = res.clipped[3]
        self.assertEqual(len(clipped), len(original))
        for got, want in zip(clipped, original):
            self.assertEqual(got, res.scale * want)
        self.assertLess(res.scale, 1.0)  # burst actually got clipped
        # outlier elements still counted as effective
        self.assertEqual(res.count, sum(
            1 for shard in workload[t] for x in shard if x != 0.0))

    def test_scale_is_fresh_each_step(self):
        workload = small_workload(steps=20)
        results, _, _ = run(OptimizedClipper, workload)
        audit = DynamicThreshold(window=64, gamma=1.5)
        for res in results:
            expected = compute_scale(res.norm, audit.threshold())
            audit.observe(res.norm)
            self.assertEqual(res.scale, expected,
                             "scale must derive from the current step")

    def test_normal_elements_not_permanently_shrunk(self):
        workload = small_workload()
        counterfactual = make_counterfactual(
            steps=90, num_shards=8, shard_elements=200,
            burst_steps=BURST_STEPS)
        results, _, _ = run(OptimizedClipper, workload)
        cf_results, _, _ = run(OptimizedClipper, counterfactual)
        for t, (res, cf) in enumerate(zip(results, cf_results)):
            if t in BURST_STEPS:
                continue
            self.assertEqual(res.scale, cf.scale,
                             f"step {t}: normal scale altered by the burst")

    def test_non_finite_gradient_rejected(self):
        comm = SimulatedCommunicator(num_shards=2)
        clipper = OptimizedClipper(comm)
        with self.assertRaises(ValueError):
            clipper.step([[1.0, float("nan")], [2.0]])
        with self.assertRaises(ValueError):
            clipper.step([[1.0], [float("inf")]])


class NumericalTests(unittest.TestCase):
    def test_high_dynamic_range_norm_accuracy(self):
        values = [(-1.0) ** i * 10.0 ** (-8.0 + 12.0 * i / 999.0)
                  for i in range(1000)]
        stats = compute_shard_stats(values)
        exact = math.hypot(*values)
        self.assertAlmostEqual(math.sqrt(stats.sumsq), exact,
                               delta=1e-12 * exact)
        self.assertEqual(stats.count, 1000)

    def test_empty_and_zero_shards_contribute_zero(self):
        self.assertEqual(compute_shard_stats([]).sumsq, 0.0)
        self.assertEqual(compute_shard_stats([]).count, 0)
        self.assertEqual(compute_shard_stats([0.0, 0.0]).count, 0)

    def test_global_zero_norm_step(self):
        comm = SimulatedCommunicator(num_shards=3)
        clipper = OptimizedClipper(comm)
        res = clipper.step([[0.0, 0.0], [], [0.0]])
        self.assertEqual(res.scale, 1.0)
        self.assertEqual(res.norm, 0.0)
        self.assertEqual(res.count, 0)
        self.assertFalse(math.isnan(res.scale))

    def test_threshold_recovers_after_anomaly_leaves_window(self):
        state = DynamicThreshold(window=8, gamma=1.5)
        for _ in range(8):
            state.observe(10.0)
        baseline = state.threshold()
        state.observe(1e9)  # single anomaly
        self.assertEqual(state.threshold(), baseline)  # median unmoved
        for _ in range(8):
            state.observe(10.0)
        self.assertEqual(state.threshold(), baseline)  # anomaly forgotten


class CommunicationTests(unittest.TestCase):
    def test_reduction_at_least_40_percent(self):
        workload = small_workload(steps=10)
        _, _, ref_comm = run(ReferenceClipper, workload)
        _, _, opt_comm = run(OptimizedClipper, workload)
        reduction = 1.0 - opt_comm.bytes_transferred / ref_comm.bytes_transferred
        self.assertGreaterEqual(reduction, 0.40)
        # 8 shards: all-gather S*(S-1)*2 floats vs all-reduce 2*(S-1)*2
        self.assertEqual(ref_comm.bytes_transferred, 10 * 8 * 7 * 2 * 8)
        self.assertEqual(opt_comm.bytes_transferred, 10 * 2 * 7 * 2 * 8)


if __name__ == "__main__":
    unittest.main()
