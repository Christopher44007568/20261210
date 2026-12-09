import unittest

from augment.dataset import SyntheticDetectionDataset
from augment.pipeline import run_reference
from augment.transforms import AugmentConfig


class ScratchMemoryTests(unittest.TestCase):
    def test_peak_scratch_within_1_5x_largest_sample(self):
        dataset = SyntheticDetectionDataset(20)
        config = AugmentConfig(
            target_h=dataset.target_h, target_w=dataset.target_w)
        _, accountant = run_reference(dataset, config, 777)
        budget = 1.5 * dataset.largest_sample_bytes
        self.assertLessEqual(
            accountant.peak_bytes, budget,
            msg=(f"peak scratch {accountant.peak_bytes} exceeds "
                 f"1.5x largest sample {budget}"))

    def test_scratch_buffers_are_released(self):
        dataset = SyntheticDetectionDataset(10)
        config = AugmentConfig(
            target_h=dataset.target_h, target_w=dataset.target_w)
        _, accountant = run_reference(dataset, config, 777)
        self.assertEqual(accountant.live_bytes, 0)


if __name__ == "__main__":
    unittest.main()
