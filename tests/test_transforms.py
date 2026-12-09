import unittest

import numpy as np

from augment.boxes import (
    apply_crop, apply_hflip, apply_offset, apply_scale)
from augment.transforms import (
    AugmentConfig, AugmentPipeline, resize_bilinear_strip)
from augment.memory import MemoryAccountant


class BoxGeometryTests(unittest.TestCase):
    def test_crop_clips_and_invalidates(self):
        boxes = np.array([
            [10.0, 10.0, 20.0, 20.0],
            [0.0, 0.0, 4.0, 4.0],
            [30.0, 30.0, 40.0, 40.0],
        ])
        mask = np.array([True, True, True])
        apply_crop(boxes, mask, 5, 5, 20, 20)
        np.testing.assert_array_equal(
            boxes[0], [5.0, 5.0, 15.0, 15.0])
        np.testing.assert_array_equal(
            boxes[1], [0.0, 0.0, -1.0, -1.0])
        self.assertFalse(mask[1])
        self.assertFalse(mask[2])
        self.assertTrue(mask[0])

    def test_crop_keeps_sub_pixel_slivers(self):
        boxes = np.array([[9.6, 10.0, 10.2, 12.0]])
        mask = np.array([True])
        apply_crop(boxes, mask, 10, 0, 20, 20)
        self.assertTrue(mask[0])
        self.assertAlmostEqual(boxes[0, 0], 0.0)
        self.assertAlmostEqual(boxes[0, 2], 0.2)

    def test_hflip_is_involution(self):
        boxes = np.array([[2.0, 3.0, 7.0, 9.0]])
        original = boxes.copy()
        apply_hflip(boxes, 20)
        np.testing.assert_allclose(
            boxes, [[13.0, 3.0, 18.0, 9.0]])
        apply_hflip(boxes, 20)
        np.testing.assert_allclose(boxes, original)

    def test_scale_and_offset_compose(self):
        boxes = np.array([[1.0, 1.0, 3.0, 5.0]])
        apply_scale(boxes, 2.0, 0.5)
        np.testing.assert_allclose(
            boxes, [[2.0, 0.5, 6.0, 2.5]])
        apply_offset(boxes, 10, 20)
        np.testing.assert_allclose(
            boxes, [[12.0, 20.5, 16.0, 22.5]])


class ResizeTests(unittest.TestCase):
    def test_identity_resize_copies(self):
        src = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)
        dst = np.zeros_like(src)
        resize_bilinear_strip(src, dst, MemoryAccountant())
        np.testing.assert_array_equal(dst, src)

    def test_upscale_constant_image(self):
        src = np.full((4, 5, 3), 77, dtype=np.uint8)
        dst = np.zeros((8, 10, 3), dtype=np.uint8)
        resize_bilinear_strip(src, dst, MemoryAccountant())
        np.testing.assert_array_equal(dst, 77)

    def test_downscale_edges_clamped(self):
        src = np.zeros((6, 6, 3), dtype=np.uint8)
        src[0, :] = 255
        dst = np.zeros((3, 3, 3), dtype=np.uint8)
        resize_bilinear_strip(src, dst, MemoryAccountant())
        self.assertTrue(np.isfinite(dst.astype(np.float32)).all())
        self.assertGreater(int(dst[0, 0, 0]), 0)

    def test_deterministic_across_instances(self):
        rng = np.random.default_rng(0)
        src = rng.integers(0, 256, size=(12, 9, 3), dtype=np.uint8)
        dst_a = np.zeros((17, 13, 3), dtype=np.uint8)
        dst_b = np.zeros((17, 13, 3), dtype=np.uint8)
        resize_bilinear_strip(src, dst_a, MemoryAccountant())
        resize_bilinear_strip(src, dst_b, MemoryAccountant())
        np.testing.assert_array_equal(dst_a, dst_b)


class PipelineShapeTests(unittest.TestCase):
    def test_output_shapes_and_dtypes(self):
        image = np.random.default_rng(1).integers(
            0, 256, size=(40, 50, 3), dtype=np.uint8)
        boxes = np.array([[5.0, 5.0, 15.0, 15.0],
                          [20.0, 20.0, 30.0, 35.0]])
        padded = np.zeros((8, 4))
        padded[:2] = boxes
        mask = np.zeros(8, dtype=bool)
        mask[:2] = True
        cfg = AugmentConfig(target_h=60, target_w=70)
        out_image, out_boxes, out_mask = AugmentPipeline(cfg).process(
            image, padded, mask, 0, 7)
        self.assertEqual(out_image.shape, (60, 70, 3))
        self.assertEqual(out_image.dtype, np.uint8)
        self.assertEqual(out_boxes.shape, (8, 4))
        self.assertEqual(out_boxes.dtype, np.float64)
        self.assertEqual(out_mask.dtype, bool)
        self.assertTrue(np.all(out_boxes[out_mask, 0] >= 0))
        self.assertTrue(np.all(out_boxes[out_mask, 2] <= 70))
        self.assertTrue(np.all(out_boxes[out_mask, 3] <= 60))


if __name__ == "__main__":
    unittest.main()
