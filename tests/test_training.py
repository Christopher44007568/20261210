import unittest

from stochround.acceptance import canonical_fingerprint, mlp_equivalence
from stochround.bias import long_run_bias_audit
from stochround.baselines import HighPrecisionUpdater, relative_error
from stochround.updater import SRUpdater
from stochround.workload import TinyMLP, generate_dataset


class TestTrainingEquivalence(unittest.TestCase):
    def test_mlp_gradients_match_finite_differences(self):
        mlp = TinyMLP(d_in=4, hidden=6, seed=3)
        x = [0.3, -1.1, 0.7, 0.2]
        y = 0.5
        theta = mlp.init_params()
        _, grad_sum, n = mlp.microbatch(theta, [x], [y])
        self.assertEqual(n, 1)
        fd = mlp.finite_difference_grad(theta, x, y)
        for i, (got, want) in enumerate(zip(grad_sum, fd)):
            self.assertAlmostEqual(got, want, delta=2e-5,
                                   msg=f"grad mismatch at {i}")

    def test_sr_trajectory_matches_float64_reference_within_1e6(self):
        result = mlp_equivalence(
            kernel="python", commits=12, accum=4, mantissa_bits=23,
            lr=0.05, beta=0.9)
        self.assertTrue(result["passed"], msg=result)
        self.assertLess(result["param_norm_relative_error"], 1e-6)
        self.assertLess(result["momentum_norm_relative_error"], 1e-6)
        self.assertLess(result["final_loss_relative_error"], 1e-6)
        self.assertEqual(result["param_grid_violations"], 0)

    def test_reruns_are_bitwise_identical(self):
        first = canonical_fingerprint(seed=123, n=128, steps=6, accum=3)
        second = canonical_fingerprint(seed=123, n=128, steps=6, accum=3)
        self.assertEqual(first["fingerprint"], second["fingerprint"])

    def test_different_seeds_diverge(self):
        a = canonical_fingerprint(seed=1, n=64, steps=4)
        b = canonical_fingerprint(seed=2, n=64, steps=4)
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])

    def test_high_precision_reference_is_exact_update(self):
        params = [0.1, -0.2, 0.3]
        ref = HighPrecisionUpdater(params, lr=0.01, beta=0.9)
        grad = [1.0, 2.0, -1.0]
        ref.commit(grad)
        # m = 0.9*0 + g ; p = p0 - lr*m
        expected = [params[i] - 0.01 * grad[i] for i in range(3)]
        for got, want in zip(ref.p, expected):
            self.assertAlmostEqual(got, want, places=15)


class TestLongRunBias(unittest.TestCase):
    def test_bias_audit_passes_at_reduced_width(self):
        result = long_run_bias_audit(k=200_000, mantissa_bits=18, seed=99)
        self.assertTrue(result["passed"], msg=result)
        self.assertLess(result["systematic_offset_rel"], 1e-7)
        # The realized up-count must be statistically consistent with the
        # unbiased rounding probability (fixed seed, but high-quality PRNG).
        self.assertLess(abs(result["z_score_vs_binomial"]), 6.0)


if __name__ == "__main__":
    unittest.main()
