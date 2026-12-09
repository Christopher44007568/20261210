import unittest

import numpy as np

from augment.boxes import apply_crop, apply_hflip
from augment.rng import sample_rng
from augment.dataset import SyntheticDetectionDataset
from augment.pipeline import run_reference
from augment.transforms import AugmentConfig


class RngSemanticsTests(unittest.TestCase):
    def test_same_pair_same_stream(self):
        a = sample_rng(99, 3).random(5)
        b = sample_rng(99, 3).random(5)
        np.testing.assert_array_equal(a, b)

    def test_index_changes_stream(self):
        a = sample_rng(99, 3).random(5)
        b = sample_rng(99, 4).random(5)
        self.assertFalse(np.array_equal(a, b))


class SmallObjectTests(unittest.TestCase):
    def test_tiny_box_survives_crop_without_being_dropped(self):
        boxes = np.array([[10.1, 10.1, 10.6, 10.9]])
        mask = np.array([True])
        apply_crop(boxes, mask, 5, 5, 40, 40)
        self.assertTrue(mask[0])
        np.testing.assert_allclose(
            boxes[0], [5.1, 5.1, 5.6, 5.9], atol=1e-12)

    def test_tiny_box_remains_valid_through_full_pipeline(self):
        dataset = SyntheticDetectionDataset(8)
        config = AugmentConfig(
            target_h=dataset.target_h, target_w=dataset.target_w)
        reference, _ = run_reference(dataset, config, 2026)
        total_input = sum(int(s.mask.sum()) for s in dataset)
        total_output = sum(item["valid_count"] for item in reference)
        self.assertLessEqual(total_output, total_input)
        for item in reference:
            valid = item["boxes"][item["mask"]]
            np.testing.assert_allclose(
                valid[:, 2], np.maximum(valid[:, 2], valid[:, 0]),
                atol=1e-5)
            np.testing.assert_allclose(
                valid[:, 3], np.maximum(valid[:, 3], valid[:, 1]),
                atol=1e-5)


class ImageBoxAlignmentTests(unittest.TestCase):
    def test_hflip_moves_marker_with_box(self):
        image = np.zeros((10, 10, 3), dtype=np.uint8)
        image[2:4, 1:4] = 255
        boxes = np.array([[1.0, 2.0, 4.0, 4.0]])
        flipped = image[:, ::-1]
        apply_hflip(boxes, 10)
        expected_x0 = 10 - 4
        expected_x1 = 10 - 1
        self.assertEqual(boxes[0, 0], expected_x0)
        self.assertEqual(boxes[0, 2], expected_x1)
        region = flipped[2:4, expected_x0:expected_x1]
        self.assertTrue((region == 255).all())

    def test_crop_moves_marker_with_box(self):
        image = np.zeros((10, 10, 3), dtype=np.uint8)
        image[5:8, 5:9] = 200
        boxes = np.array([[5.0, 5.0, 9.0, 8.0]])
        mask = np.array([True])
        cropped = image[3:9, 2:10]
        apply_crop(boxes, mask, 2, 3, 8, 6)
        self.assertTrue(mask[0])
        np.testing.assert_array_equal(
            boxes[0], [3.0, 2.0, 7.0, 5.0])
        x0, y0, x1, y1 = boxes[0].astype(int)
        region = cropped[y0:y1, x0:x1]
        self.assertTrue((region == 200).all())


if __name__ == "__main__":
    unittest.main()
