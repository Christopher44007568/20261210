"""Unit tests for the psi PSI component (stdlib unittest, no third-party deps)."""

from __future__ import annotations

import json
import math
import random
import sys
import unittest
from bisect import bisect_left
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psi  # noqa: E402
from psi import (  # noqa: E402
    BIN_STRUCTURAL_EMPTY,
    PSI,
    PSITracker,
    BinHistogram,
    BinScheme,
    ZERO_EPSILON,
    ZERO_STRICT,
    psi_score,
)
from psi.reference import whole_batch_feature  # noqa: E402


class TestBinScheme(unittest.TestCase):
    def test_fixed_boundary_ownership_is_right_bin(self):
        scheme = BinScheme.fixed([0.0, 1.0, 2.0], n_bins=4)
        self.assertEqual(scheme.assign(0.0), 1)   # cut belongs to upper bin
        self.assertEqual(scheme.assign(1.0), 2)
        self.assertEqual(scheme.assign(2.0), 3)
        self.assertEqual(scheme.assign(-0.0), 1)  # -0.0 == 0.0
        self.assertEqual(scheme.assign(-1e-12), 0)
        self.assertEqual(scheme.assign(1e-12), 1)
        self.assertEqual(scheme.assign(1.999999999), 2)
        self.assertEqual(scheme.assign(2.0 + 1e-12), 3)

    def test_open_tails_accept_extremes(self):
        scheme = BinScheme.fixed([-1.0, 0.0, 1.0], 4)
        for value in (1e308, -1e308, math.inf, -math.inf, 10**400, -(10**400)):
            index = scheme.assign(value)
            self.assertIn(index, (0, 3), value)
        self.assertEqual(scheme.assign(math.inf), 3)
        self.assertEqual(scheme.assign(-math.inf), 0)

    def test_strict_fixed_rejects_duplicate_cuts(self):
        with self.assertRaises(psi.BinSchemeError):
            BinScheme.fixed([0.0, 0.0, 1.0], 4)
        scheme = BinScheme.fixed([0.0, 0.0, 1.0], 4, strict=False)
        self.assertFalse(scheme.strict_edges)
        self.assertTrue(scheme.is_structural_empty(1))
        self.assertEqual(scheme.interval_label(1), "[0, 0)")

    def test_from_full_edges_routes_outer_values_to_tails(self):
        scheme = BinScheme.from_edges([0.0, 1.0, 2.0, 3.0], n_bins=3)
        self.assertEqual(len(scheme.cuts), 2)
        self.assertEqual(scheme.assign(0.0), 0)
        self.assertEqual(scheme.assign(3.0), 2)
        self.assertEqual(scheme.assign(-5.0), 0)
        self.assertEqual(scheme.assign(99.0), 2)

    def test_quantile_scheme_shape_and_determinism(self):
        rng = random.Random(3)
        values = [rng.gauss(0, 1) for _ in range(500)]
        first = BinScheme.quantile(values, 10, name="q")
        second = BinScheme.quantile(values, 10)
        self.assertEqual(first.cuts, second.cuts)
        self.assertEqual(first.n_bins, 10)
        self.assertEqual(len(first.cuts), 9)
        self.assertTrue(all(first.cuts[i] <= first.cuts[i + 1] for i in range(8)))
        audit = first.audit_boundaries()
        self.assertTrue(audit["strict_edges"])

    def test_constant_reference_keeps_all_bins(self):
        scheme = BinScheme.quantile([7.0] * 50, 10)
        self.assertTrue(scheme.is_constant_reference)
        self.assertEqual(len(scheme.cuts), 9)
        # Constant mass lands in the last bin under the bisect_right rule;
        # bins 1..8 are explicit structural-empty slots.
        self.assertEqual(scheme.assign(7.0), 9)
        self.assertEqual(scheme.assign(6.0), 0)
        self.assertEqual(scheme.assign(8.0), 9)
        self.assertEqual(sum(1 for i in range(10) if scheme.is_structural_empty(i)), 8)

    def test_equal_width_constant(self):
        scheme = BinScheme.equal_width([3, 3, 3], 5)
        self.assertEqual(scheme.cuts, (3.0, 3.0, 3.0, 3.0))
        self.assertEqual(scheme.assign(3), 4)

    def test_scheme_json_roundtrip(self):
        scheme = BinScheme.quantile([1.0, 2.0, 3.0, 4.0, 5.0], 4)
        restored = BinScheme.from_dict(json.loads(json.dumps(scheme.to_dict())))
        self.assertTrue(scheme.same_partition(restored))

    def test_nan_rejected_by_assign(self):
        scheme = BinScheme.fixed([0.0], 2)
        with self.assertRaises(psi.BinSchemeError):
            scheme.assign(float("nan"))


class TestHistogram(unittest.TestCase):
    def test_counts_and_proportions(self):
        scheme = BinScheme.fixed([0.0, 1.0], 3)
        hist = BinHistogram(scheme)
        hist.add_many([-1, 0, 0.5, 1, 2, math.inf])
        self.assertEqual(hist.counts, [1, 2, 3])
        self.assertEqual(hist.total, 6)
        self.assertAlmostEqual(sum(hist.proportions()), 1.0)

    def test_none_and_nan_are_invalid_not_bins(self):
        scheme = BinScheme.fixed([0.0], 2)
        hist = BinHistogram(scheme)
        assigned = hist.add_many([1.0, float("nan"), None, 2.0])
        self.assertEqual(assigned, 2)
        self.assertEqual(hist.invalid, 2)
        self.assertEqual(hist.total, 2)

    def test_merge_is_exact_and_order_independent(self):
        scheme = BinScheme.fixed([0.0, 1.0], 3)
        h1 = BinHistogram(scheme)
        h2 = BinHistogram(scheme)
        h1.add_many([0, 0.5])
        h2.add_many([1, 2, 3])
        merged = h1.merged(h2)
        # Right-bin boundary rule: 0 -> bin 1 ([0,1)), 1 -> bin 2 ([1,inf)).
        self.assertEqual(merged.counts, [0, 2, 3])
        other_order = h2.merged(h1)
        self.assertEqual(other_order.counts, merged.counts)

    def test_merge_rejects_different_partition(self):
        h1 = BinHistogram(BinScheme.fixed([0.0], 2))
        h2 = BinHistogram(BinScheme.fixed([1.0], 2))
        with self.assertRaises(psi.BinSchemeError):
            h1.merge(h2)

    def test_state_size_does_not_grow_with_batches(self):
        scheme = BinScheme.fixed([-2.0, -1.0, 0.0, 1.0, 2.0], 6)
        sizes = []
        rng = random.Random(5)
        for batches in (10, 1000):
            hist = BinHistogram(scheme)
            for _ in range(batches):
                hist.add_many([rng.gauss(0, 1) for _ in range(64)])
            sizes.append(hist.state_size_bytes())
        self.assertEqual(sizes[0], sizes[1])


class TestPSIMath(unittest.TestCase):
    def test_identical_distributions_psi_zero(self):
        values = [math.sin(i / 7.0) for i in range(1000)]
        result = psi_score(values, values, 10, "quantile")
        self.assertAlmostEqual(result, 0.0, places=12)

    def test_known_shift_direction_and_band(self):
        rng = random.Random(9)
        base = [rng.gauss(0, 1) for _ in range(4000)]
        stable = [rng.gauss(0.02, 1.0) for _ in range(4000)]
        shifted = [rng.gauss(0.8, 1.2) for _ in range(4000)]
        self.assertLess(psi_score(base, stable, 10), 0.1)
        self.assertGreater(psi_score(base, shifted, 10), 0.25)

    def test_matches_decimal_reference_random(self):
        rng = random.Random(123)
        for seed in range(8):
            r = random.Random(100 + seed)
            base = [r.gauss(0, 1) for _ in range(r.choice([120, 500, 2000]))]
            current = [r.gauss(r.uniform(-0.6, 0.6), r.uniform(0.7, 1.4)) for _ in range(800)]
            tracker = PSITracker.fit(base, 10, "quantile")
            tracker.update_many(current)
            report = tracker.report()
            ref = whole_batch_feature("x", base, current, n_bins=10, strategy="quantile")
            self.assertEqual([b.base_count for b in report.bins], ref.base_counts)
            self.assertEqual([b.current_count for b in report.bins], ref.current_counts)
            self.assertAlmostEqual(report.psi, ref.psi, delta=1e-9)

    def test_zero_policies(self):
        scheme = BinScheme.fixed([0.0, 1.0], 3)
        tracker = PSITracker(scheme, name="z", zero_policy=ZERO_STRICT)
        tracker.add_baseline([0.5, 0.5])
        tracker.update_many([2.0, 2.0])  # only last bin populated on current side
        report = tracker.report()
        self.assertFalse(report.psi_finite)
        self.assertTrue(math.isinf(report.psi))
        self.assertEqual(report.level, psi.LEVEL_NON_FINITE)

        tracker_eps = PSITracker(scheme, name="z")
        tracker_eps.add_baseline([0.5, 0.5])
        tracker_eps.update_many([2.0, 2.0])
        eps_report = tracker_eps.report()
        self.assertTrue(eps_report.psi_finite)
        self.assertGreater(eps_report.psi, 0.0)
        statuses = {b.index: b.status for b in eps_report.bins}
        self.assertEqual(statuses[0], psi.BIN_BOTH_EMPTY)
        self.assertEqual(statuses[1], psi.BIN_CURRENT_EMPTY)
        self.assertEqual(statuses[2], psi.BIN_BASE_EMPTY)
        # The strict-policy tracker has the same count pattern.
        strict_statuses = {b.index: b.status for b in report.bins}
        self.assertEqual(strict_statuses[0], psi.BIN_BOTH_EMPTY)
        self.assertEqual(strict_statuses[1], psi.BIN_CURRENT_EMPTY)
        self.assertEqual(strict_statuses[2], psi.BIN_BASE_EMPTY)

    def test_smooth_policy_matches_reference(self):
        base = [0.0, 0.5, 1.5]
        current = [0.2, 2.0, 2.5]
        report = psi.psi_detail(base, current, n_bins=3, cuts=[0.0, 1.0],
                                 zero_policy=psi.ZERO_SMOOTH, smooth_alpha=0.5)
        ref = whole_batch_feature("x", base, current, n_bins=3, cuts=[0.0, 1.0],
                                  zero_policy=psi.ZERO_SMOOTH, smooth_alpha=0.5)
        self.assertAlmostEqual(report.psi, ref.psi, delta=1e-12)

    def test_psi_score_with_explicit_cuts_includes_baseline(self):
        # Hand-checkable counts with cuts [1, 2], K=3:
        # base    [0,1,2,3,4] -> counts [1, 1, 3], proportions [.2,.2,.6]
        # current [0,1,1,2,3] -> counts [1, 2, 2], proportions [.2,.4,.4]
        value = psi_score([0, 1, 2, 3, 4], [0, 1, 1, 2, 3],
                           n_bins=3, cuts=[1.0, 2.0])
        # bin1: +0.2*ln(2); bin2: -0.2*ln(2/3) = +0.2*ln(3/2)
        expected = 0.2 * math.log(2.0) - 0.2 * math.log(2.0 / 3.0)
        self.assertAlmostEqual(value, expected, places=12)
        ref = whole_batch_feature("x", [0, 1, 2, 3, 4], [0, 1, 1, 2, 3],
                                  n_bins=3, cuts=[1.0, 2.0])
        self.assertAlmostEqual(value, ref.psi, delta=1e-12)

    def test_psi_score_quantile_matches_detail(self):
        rng = random.Random(321)
        base = [rng.gauss(0, 1) for _ in range(1000)]
        current = [rng.gauss(0.3, 1) for _ in range(1000)]
        scalar = psi_score(base, current, 10, "quantile")
        detail = psi.psi_detail(base, current, 10, "quantile")
        self.assertEqual(scalar, detail.psi)


class TestBatchMergeAndOrder(unittest.TestCase):
    def _data(self):
        rng = random.Random(2024)
        base = [rng.gauss(0, 1) for _ in range(3000)]
        current = [rng.gauss(0.25, 1.05) for _ in range(3000)]
        return base, current

    def test_split_batches_equal_one_shot(self):
        base, current = self._data()
        one_shot = PSITracker.fit(base, 10, "quantile")
        one_shot.update_many(current)
        expected = one_shot.report()

        split = PSITracker.fit(base, 10, "quantile")
        for start in range(0, len(current), 37):
            split.update_many(current[start : start + 37])
        actual = split.report()
        self.assertEqual([b.current_count for b in actual.bins],
                         [b.current_count for b in expected.bins])
        self.assertAlmostEqual(actual.psi, expected.psi, places=14)

    def test_batch_permutations_identical(self):
        base, current = self._data()
        batches = [current[i : i + 137] for i in range(0, len(current), 137)]
        signatures = []
        perms = (tuple(range(len(batches))), tuple(reversed(range(len(batches)))),
                 tuple((i * 7) % len(batches) for i in range(len(batches))))
        for perm in perms:
            monitor = PSI(n_bins=10, strategy="quantile")
            monitor.fit_baseline({"f": base})
            for index in perm:
                monitor.update_current({"f": batches[index]})
            report = monitor.report()
            signatures.append(json.dumps(report.to_dict(), sort_keys=True))
        self.assertEqual(len(set(signatures)), 1)

    def test_tracker_merge(self):
        base, current = self._data()
        scheme = BinScheme.quantile(base, 10)
        a = PSITracker(scheme, name="f")
        b = PSITracker(scheme, name="f")
        a.add_baseline(base[:1500])
        b.add_baseline(base[1500:])
        a.update_many(current[:1500])
        b.update_many(current[1500:])
        merged = a.merged(b)
        direct = PSITracker(scheme, name="f")
        direct.add_baseline(base)
        direct.update_many(current)
        self.assertEqual(merged.baseline.counts, direct.baseline.counts)
        self.assertEqual(merged.report().psi, direct.report().psi)

    def test_state_dict_roundtrip(self):
        base, current = self._data()
        tracker = PSITracker.fit(base, 8, "width", name="w")
        tracker.update_many(current[:500])
        restored = PSITracker.from_state_dict(tracker.state_dict())
        restored.update_many(current[500:])
        tracker.update_many(current[500:])
        self.assertEqual(restored.report().to_dict(), tracker.report().to_dict())

    def test_from_batches_and_fit_schemes_workflow(self):
        rng = random.Random(404)
        base_batches = [{"f": [rng.gauss(0, 1) for _ in range(300)]} for _ in range(4)]
        cur_batches = [{"f": [rng.gauss(0.3, 1) for _ in range(200)]} for _ in range(5)]
        base_all = [value for batch in base_batches for value in batch["f"]]
        cur_all = [value for batch in cur_batches for value in batch["f"]]

        batched = PSI.from_batches(base_batches, cur_batches, n_bins=8)
        direct = PSI(n_bins=8)
        direct.fit_baseline({"f": base_all})
        direct.update_current({"f": cur_all})
        self.assertEqual(
            batched.report().feature("f").to_dict()["bins"],
            direct.report().feature("f").to_dict()["bins"],
        )

        split_baseline = PSI(n_bins=8)
        split_baseline.fit_schemes({"f": base_all})
        for batch in base_batches:
            split_baseline.add_baseline(batch)
        for batch in cur_batches:
            split_baseline.update_current(batch)
        self.assertAlmostEqual(
            split_baseline.report().feature("f").psi,
            direct.report().feature("f").psi,
            places=14,
        )

    def test_update_before_fit_raises(self):
        monitor = PSI(n_bins=8)
        with self.assertRaises(KeyError):
            monitor.update_current({"f": [1.0, 2.0]})


class TestMultiFeature(unittest.TestCase):
    def test_dict_and_row_inputs_agree(self):
        rng = random.Random(77)
        cols = {
            "age": [rng.gauss(35, 8) for _ in range(800)],
            "score": [rng.gauss(650, 60) for _ in range(800)],
        }
        cur = {
            "age": [rng.gauss(40, 9) for _ in range(800)],
            "score": [rng.gauss(652, 61) for _ in range(800)],
        }
        m1 = PSI(n_bins=10)
        m1.fit_baseline(cols)
        m1.update_current(cur)
        r1 = m1.report()

        rows_base = [{"age": a, "score": s} for a, s in zip(cols["age"], cols["score"])]
        rows_cur = [{"age": a, "score": s} for a, s in zip(cur["age"], cur["score"])]
        m2 = PSI(n_bins=10)
        m2.fit_baseline(rows_base)
        m2.update_current(rows_cur)
        r2 = m2.report()
        self.assertEqual(r1.names(), r2.names())
        for n1, n2 in zip(r1.features, r2.features):
            self.assertEqual([b.base_count for b in n1.bins], [b.base_count for b in n2.bins])
            self.assertAlmostEqual(n1.psi, n2.psi, places=12)

    def test_mean_can_hide_bad_feature_but_per_feature_visible(self):
        rng = random.Random(88)
        stable_columns = {}
        for j in range(6):
            stable_columns[f"stable_{j}"] = (
                [rng.gauss(0.0, 1.0 + 0.05 * j) for _ in range(2000)],
                [rng.gauss(0.01, 1.0 + 0.05 * j) for _ in range(2000)],
            )
        # Boundary-trap feature: many values exactly on fixed cuts.
        cuts = [-1.0, 0.0, 1.0]
        trap_base = [float(v) for v in (-1, 0, 1, 0, 0, 1, -1, 0)] * 250
        trap_cur = [float(v) for v in (0, 1, 1, 1, 0, 0, -1, 1)] * 250

        baseline = {name: pair[0] for name, pair in stable_columns.items()}
        current = {name: pair[1] for name, pair in stable_columns.items()}
        baseline["trap"] = trap_base
        current["trap"] = trap_cur

        monitor = PSI(n_bins=10, schemes={"trap": BinScheme.fixed(cuts, 4)})
        monitor.fit_baseline(baseline)
        monitor.update_current(current)
        report = monitor.report(aggregation="mean")
        # Six stable features dilute the single boundary-misaligned trap so the
        # cross-feature average stays under the stability threshold...
        self.assertLess(report.psi_mean, 0.1)
        trap = report.feature("trap")
        ref_trap = whole_batch_feature("trap", trap_base, trap_cur, n_bins=4, cuts=cuts)
        self.assertEqual([b.base_count for b in trap.bins], ref_trap.base_counts)
        self.assertEqual([b.current_count for b in trap.bins], ref_trap.current_counts)
        self.assertAlmostEqual(trap.psi, ref_trap.psi, delta=1e-12)
        self.assertGreater(trap.psi, 0.25)

        # A wrong boundary convention (boundary to the left bin) shifts the
        # trap counts; the component's right-bin rule must not match it.
        wrong_base = [0] * 4
        for value in trap_base:
            wrong_base[bisect_left(cuts, value)] += 1
        correct_base = [b.base_count for b in trap.bins]
        self.assertNotEqual(wrong_base, correct_base)

        # ...but the per-feature verdict and max aggregation still fail.
        self.assertIn("trap", report.unstable_features())
        self.assertEqual(report.level, psi.LEVEL_UNSTABLE)
        self.assertGreaterEqual(report.psi_max, 0.25)

    def test_merge_multi_feature(self):
        rng = random.Random(99)
        base_a = [rng.gauss(0, 1) for _ in range(1000)]
        cur_a = [rng.gauss(0.1, 1) for _ in range(1000)]
        scheme = BinScheme.quantile(base_a, 8)
        d1 = PSI(n_bins=8, schemes={"a": scheme})
        d2 = PSI(n_bins=8, schemes={"a": scheme})
        d1.add_baseline({"a": base_a[:500]})
        d1.update_current({"a": cur_a[:500]})
        d2.add_baseline({"a": base_a[500:]})
        d2.update_current({"a": cur_a[500:]})
        d1.merge(d2)
        direct = PSI(n_bins=8, schemes={"a": scheme})
        direct.add_baseline({"a": base_a})
        direct.update_current({"a": cur_a})
        self.assertEqual(d1.report().feature("a").to_dict()["bins"],
                         direct.report().feature("a").to_dict()["bins"])
        self.assertAlmostEqual(d1.report().feature("a").psi,
                               direct.report().feature("a").psi, places=14)


class TestSpecialScenarios(unittest.TestCase):
    def test_constant_vs_constant_is_zero_with_all_bins(self):
        monitor = PSI(n_bins=10, strategy="quantile")
        monitor.fit_baseline({"c": [42.0] * 1000})
        monitor.update_current({"c": [42.0] * 1000})
        feature = monitor.report().feature("c")
        self.assertAlmostEqual(feature.psi, 0.0, places=12)
        self.assertEqual(feature.n_bins, 10)
        self.assertEqual(len(feature.bins), 10)
        self.assertGreaterEqual(len(feature.structural_empty_indices), 8)
        self.assertEqual(feature.base_total, 1000)
        self.assertEqual(feature.current_total, 1000)

    def test_extreme_values_never_lost(self):
        base = [0.0, 1.0, 2.0] + [1e308, -1e308, math.inf, -math.inf]
        current = [1e308, -1e308, math.inf, -math.inf, 0.0, 5.0]
        detail = psi.psi_detail(base, current, n_bins=5, strategy="width")
        self.assertEqual(detail.base_total, len(base))
        self.assertEqual(detail.current_total, len(current))
        self.assertEqual(sum(b.base_count for b in detail.bins), len(base))
        self.assertEqual(sum(b.current_count for b in detail.bins), len(current))
        self.assertTrue(math.isfinite(detail.psi) or not detail.psi_finite)

    def test_denominator_is_raw_count_and_proportions_exact(self):
        cuts = [0.0, 1.0]
        detail = psi.psi_detail([0.2, 0.8, 1.5], [0.2, 0.2, 0.8, 2.0], n_bins=3, cuts=cuts)
        for bin_report in detail.bins:
            self.assertAlmostEqual(
                bin_report.base_proportion,
                bin_report.base_count / detail.base_total,
                places=15,
            )
            self.assertAlmostEqual(
                bin_report.current_proportion,
                bin_report.current_count / detail.current_total,
                places=15,
            )

    def test_top_level_alias_module(self):
        import population_stability as ps_alias

        self.assertIs(ps_alias.PSI, PSI)
        self.assertTrue(hasattr(ps_alias, "psi_score"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
