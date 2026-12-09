import unittest

import numpy as np

from augment.dataset import SyntheticDetectionDataset
from augment.pipeline import MultiWorkerPipeline, run_reference
from augment.transforms import AugmentConfig


SEED = 12345
NUM_SAMPLES = 24


def _build():
    dataset = SyntheticDetectionDataset(NUM_SAMPLES)
    config = AugmentConfig(
        target_h=dataset.target_h, target_w=dataset.target_w)
    return dataset, config


class ReferenceWorkerParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.config = _build()
        cls.reference, cls.accountant = run_reference(
            cls.dataset, cls.config, SEED)

    def _assert_parity(self, worker_results):
        self.assertEqual(len(worker_results), len(self.reference))
        for expected, actual in zip(self.reference, worker_results):
            self.assertEqual(actual["index"], expected["index"])
            np.testing.assert_array_equal(
                actual["image"], expected["image"])
            np.testing.assert_allclose(
                actual["boxes"], expected["boxes"], atol=1e-5)
            np.testing.assert_array_equal(
                actual["mask"], expected["mask"])
            self.assertEqual(
                actual["valid_count"], expected["valid_count"])

    def test_indices_and_sample_count_preserved(self):
        indices = [item["index"] for item in self.reference]
        self.assertEqual(indices, list(range(NUM_SAMPLES)))
        self.assertEqual(len(self.reference), len(self.dataset))

    def test_one_worker_parity(self):
        with MultiWorkerPipeline(self.config, SEED, 1) as pool:
            self._assert_parity(pool.run(self.dataset))

    def test_two_worker_parity(self):
        with MultiWorkerPipeline(self.config, SEED, 2) as pool:
            self._assert_parity(pool.run(self.dataset))

    def test_four_worker_parity_small_in_flight(self):
        with MultiWorkerPipeline(
                self.config, SEED, 4, max_in_flight=4) as pool:
            self._assert_parity(pool.run(self.dataset))

    def test_spawn_start_method_parity(self):
        with MultiWorkerPipeline(
                self.config, SEED, 3, start_method="spawn") as pool:
            self._assert_parity(pool.run(self.dataset))

    def test_reruns_are_identical(self):
        with MultiWorkerPipeline(self.config, SEED, 3) as pool:
            first = pool.run(self.dataset)
        with MultiWorkerPipeline(self.config, SEED, 3) as pool:
            second = pool.run(self.dataset)
        for left, right in zip(first, second):
            np.testing.assert_array_equal(left["image"], right["image"])
            np.testing.assert_allclose(
                left["boxes"], right["boxes"], atol=0.0)
            np.testing.assert_array_equal(left["mask"], right["mask"])

    def test_different_seed_changes_output(self):
        other, _ = run_reference(self.dataset, self.config, SEED + 1)
        changed = any(
            not np.array_equal(a["image"], b["image"])
            for a, b in zip(self.reference, other))
        self.assertTrue(changed)

    def test_shuffled_and_duplicated_indices_keep_position_order(self):
        order = [7, 0, 3, 3, 9, 1, 5, 2, 8, 4, 6, 0]
        stream = [self.dataset[i] for i in order]
        with MultiWorkerPipeline(
                self.config, SEED, 4, max_in_flight=4) as pool:
            results = pool.run(stream)
        self.assertEqual(len(results), len(stream))
        for position, (result, sample) in enumerate(
                zip(results, stream)):
            expected = self.reference[sample.index]
            self.assertEqual(result["position"], position)
            self.assertEqual(result["index"], sample.index)
            np.testing.assert_array_equal(
                result["image"], expected["image"])
            np.testing.assert_allclose(
                result["boxes"], expected["boxes"], atol=1e-5)
            np.testing.assert_array_equal(
                result["mask"], expected["mask"])


if __name__ == "__main__":
    unittest.main()
