import unittest

from stochround.accumulation import GradientAccumulator


class TestGradientAccumulation(unittest.TestCase):
    def test_sum_then_divide_equals_single_batch(self):
        size = 4
        acc = GradientAccumulator(size)
        micro_grads = [
            [1.0, 2.0, 3.0, 4.0],
            [2.0, 0.0, 1.0, -1.0],
            [0.0, 1.0, 0.0, 2.0],
        ]
        counts = [4, 6, 2]  # unequal micro-batch sample counts
        for g, n in zip(micro_grads, counts):
            acc.add_sum(g, n)
        total_samples = sum(counts)
        # Correct sum semantics: each micro gradient is already a sum.
        expected = [
            sum(mg[i] for mg in micro_grads) / total_samples for i in range(size)
        ]
        self.assertEqual(acc.total_samples, 12)
        self.assertEqual(acc.micro_batches, 3)
        for got, want in zip(acc.normalized(), expected):
            self.assertAlmostEqual(got, want, places=15)

    def test_weighted_helper_counts_each_micro_as_one(self):
        acc = GradientAccumulator(2)
        acc.add_weighted([1.0, 1.0])
        acc.add_weighted([3.0, 5.0])
        self.assertEqual(acc.normalized(), [2.0, 3.0])

    def test_empty_window_rejected(self):
        acc = GradientAccumulator(3)
        with self.assertRaises(RuntimeError):
            acc.normalized()

    def test_length_validation(self):
        acc = GradientAccumulator(3)
        with self.assertRaises(ValueError):
            acc.add_sum([1.0, 2.0], 1)

    def test_state_roundtrip(self):
        acc = GradientAccumulator(3)
        acc.add_sum([1.0, 2.0, 3.0], 5)
        restored = GradientAccumulator(3)
        restored.load_state(acc.state())
        self.assertEqual(restored.state(), acc.state())
        acc.reset()
        self.assertTrue(acc.is_empty())


if __name__ == "__main__":
    unittest.main()
