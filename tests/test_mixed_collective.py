import unittest

import numpy as np

from mixed_collective import (
    DType,
    LocalTransport,
    Tensor,
    allreduce_sum,
    baseline_allreduce_sum,
    high_precision_sum,
)

TOL = 1e-6


def make_tensors(values_per_rank, dtypes):
    return [
        Tensor.from_float32(np.asarray(v, dtype=np.float32), dt)
        for v, dt in zip(values_per_rank, dtypes)
    ]


class TestEdgeCases(unittest.TestCase):
    def test_all_ranks_empty(self):
        tensors = make_tensors([[], [], []], [DType.BF16, DType.FP16, DType.FP32])
        outs, stats = allreduce_sum(tensors)
        self.assertEqual([o.size for o in outs], [0, 0, 0])
        self.assertEqual(stats.working_bytes, 0)
        self.assertEqual(stats.n_chunks, 0)

    def test_mixed_empty_and_nonempty_rejected(self):
        tensors = make_tensors([[], [1.0, 2.0]], [DType.FP32, DType.FP32])
        with self.assertRaises(ValueError):
            allreduce_sum(tensors)

    def test_odd_length(self):
        rng = np.random.default_rng(7)
        n = 999_983  # prime
        values = [rng.uniform(-1, 1, n).astype(np.float32) for _ in range(3)]
        tensors = make_tensors(values, [DType.BF16, DType.FP16, DType.FP32])
        outs, stats = allreduce_sum(tensors)
        ref = high_precision_sum(tensors)
        for out in outs:
            self.assertEqual(out.size, n)
            self.assertLessEqual(float(np.max(np.abs(out - ref))), TOL)
        self.assertGreater(stats.n_chunks, 1)  # remainder chunk handled

    def test_non_contiguous_layouts(self):
        rng = np.random.default_rng(11)
        n = 50_001
        base = rng.uniform(-1, 1, 2 * n).astype(np.float32)
        strided = Tensor(base[::2], DType.FP32)  # stride-2 view
        matrix = rng.uniform(-1, 1, (3, n // 3)).astype(np.float32)
        transposed = Tensor(matrix.T, DType.FP32)  # transposed view, F-order
        dense = Tensor.from_float32(rng.uniform(-1, 1, n).astype(np.float32), DType.FP16)
        tensors = [strided, transposed, dense]
        self.assertFalse(strided.c_contiguous)
        self.assertFalse(transposed.c_contiguous)
        outs, _ = allreduce_sum(tensors)
        ref = high_precision_sum(tensors)
        for out in outs:
            self.assertLessEqual(float(np.max(np.abs(out.reshape(-1) - ref))), TOL)

    def test_storage_dtype_mismatch_rejected(self):
        with self.assertRaises(TypeError):
            Tensor(np.zeros(4, np.float64), DType.FP32)  # would silently truncate
        with self.assertRaises(TypeError):
            Tensor(np.zeros(4, np.float32), DType.BF16)

    def test_output_dtype_must_be_explicit_and_supported(self):
        tensors = make_tensors([[1.0], [2.0]], [DType.FP32, DType.FP32])
        with self.assertRaises(TypeError):
            allreduce_sum(tensors, output_dtype=np.float16)


class TestNumerics(unittest.TestCase):
    def test_mixed_dtypes_match_high_precision_path(self):
        rng = np.random.default_rng(3)
        n = 200_003
        values = [rng.uniform(-1, 1, n).astype(np.float32) for _ in range(4)]
        dtypes = [DType.BF16, DType.FP16, DType.FP32, DType.BF16]
        tensors = make_tensors(values, dtypes)
        outs, _ = allreduce_sum(tensors)
        ref = high_precision_sum(tensors)
        for out in outs:
            self.assertLessEqual(float(np.max(np.abs(out - ref))), TOL)

    def test_matches_baseline_convert_then_communicate(self):
        rng = np.random.default_rng(5)
        n = 100_003
        values = [rng.uniform(-1, 1, n).astype(np.float32) for _ in range(3)]
        tensors = make_tensors(values, [DType.BF16, DType.FP16, DType.FP32])
        outs, _ = allreduce_sum(tensors)
        base_outs, _ = baseline_allreduce_sum(tensors)
        for out, ref in zip(outs, base_outs):
            self.assertLessEqual(float(np.max(np.abs(out - ref))), TOL)

    def test_result_independent_of_dtype_mix(self):
        # Same logical values, exactly representable in every dtype: the
        # result must not depend on which dtype each rank used.
        rng = np.random.default_rng(13)
        n = 10_001
        values = [(rng.integers(-64, 64, n).astype(np.float32) / 4) for _ in range(3)]
        outs_by_mix = []
        for dtypes in (
            [DType.BF16, DType.FP16, DType.FP32],
            [DType.FP32, DType.FP32, DType.FP32],
            [DType.FP16, DType.BF16, DType.FP16],
        ):
            tensors = make_tensors(values, dtypes)
            outs, _ = allreduce_sum(tensors)
            outs_by_mix.append(outs[0])
        for other in outs_by_mix[1:]:
            np.testing.assert_array_equal(outs_by_mix[0], other)


class TestDeterminism(unittest.TestCase):
    def test_shuffled_delivery_same_bits_same_receive_counts(self):
        rng = np.random.default_rng(17)
        n = 30_001
        values = [rng.uniform(-1, 1, n).astype(np.float32) for _ in range(4)]
        dtypes = [DType.BF16, DType.FP16, DType.FP32, DType.FP16]
        tensors = make_tensors(values, dtypes)

        reference_outs = None
        reference_counts = None
        for seed in range(5):
            transport = LocalTransport(seed=seed, track_receives=True)
            outs, _ = allreduce_sum(tensors, transport=transport)
            counts = transport.receive_counts(len(tensors), n)
            # every element received exactly once per rank, regardless of order
            self.assertTrue(np.all(counts == 1))
            if reference_outs is None:
                reference_outs, reference_counts = outs, counts
            else:
                for got, want in zip(outs, reference_outs):
                    np.testing.assert_array_equal(got, want)
                np.testing.assert_array_equal(counts, reference_counts)


class TestWorkingMemory(unittest.TestCase):
    def test_working_memory_below_15_percent_of_largest_input(self):
        rng = np.random.default_rng(23)
        n = 1_000_003
        values = [rng.uniform(-1, 1, n).astype(np.float32) for _ in range(4)]
        tensors = make_tensors(values, [DType.BF16, DType.FP16, DType.FP32, DType.FP32])
        _, stats = allreduce_sum(tensors)
        self.assertLess(stats.working_bytes, 0.15 * stats.max_input_bytes)


if __name__ == "__main__":
    unittest.main()
