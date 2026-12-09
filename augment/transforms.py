"""Geometric augmentation pipeline with image/box alignment.

The pipeline draws random numbers in one fixed order per sample:

1. crop decision + crop window parameters
2. horizontal-flip decision
3. independent x/y scale factors

Because the RNG is bound to ``(base_seed, sample_index)`` (see
:mod:`augment.rng`), every worker and the single-process reference produce
bit-identical images and coordinate-identical boxes for the same sample.

Bilinear resizing is implemented in four-row vectorized blocks so the
largest scratch buffer is a small float32 blend tile, keeping peak
temporary memory well under the 1.5x largest-sample budget.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import boxes as boxops
from .memory import MemoryAccountant
from .rng import sample_rng


@dataclass(frozen=True)
class AugmentConfig:
    target_h: int
    target_w: int
    fill: int = 114
    crop_prob: float = 0.8
    crop_scale_min: float = 0.6
    crop_scale_max: float = 1.0
    crop_ratio_min: float = 0.75
    crop_ratio_max: float = 4.0 / 3.0
    flip_prob: float = 0.5
    scale_min: float = 0.8
    scale_max: float = 1.2


def resize_bilinear_strip(src: np.ndarray, dst: np.ndarray,
                          accountant: MemoryAccountant) -> None:
    """Resize uint8 HWC ``src`` into preallocated uint8 ``dst``.

    Custom bilinear implementation with edge-clamped coordinates; identical
    bit output in every process because the arithmetic is plain numpy.  The
    only large scratch buffer is one output-sized float32 blend buffer, so
    peak temporary memory stays under the 1.5x largest-sample budget.
    """
    src_h, src_w, channels = src.shape
    dst_h, dst_w = dst.shape[0], dst.shape[1]
    if dst_h == src_h and dst_w == src_w:
        np.copyto(dst, src)
        return
    scale_y = src_h / dst_h
    scale_x = src_w / dst_w
    grid_y = (np.arange(dst_h, dtype=np.float32) + 0.5) * scale_y - 0.5
    grid_x = (np.arange(dst_w, dtype=np.float32) + 0.5) * scale_x - 0.5
    fy = grid_y - np.floor(grid_y)
    fx = grid_x - np.floor(grid_x)
    iy0 = np.clip(np.floor(grid_y), 0, src_h - 1).astype(np.int64)
    ix0 = np.clip(np.floor(grid_x), 0, src_w - 1).astype(np.int64)
    iy1 = np.minimum(iy0 + 1, src_h - 1)
    ix1 = np.minimum(ix0 + 1, src_w - 1)
    block = 4
    with accountant.scratch(
            (min(block, dst_h), dst_w, channels), np.float32) as blend:
        fx_3d = fx[None, :, None]
        for start in range(0, dst_h, block):
            end = min(start + block, dst_h)
            fy_3d = fy[start:end, None, None]
            rows = np.arange(start, end)
            top_left = src[iy0[rows, None], ix0[None, :]].astype(np.float32)
            top_right = src[iy0[rows, None], ix1[None, :]].astype(np.float32)
            bottom_left = src[
                iy1[rows, None], ix0[None, :]].astype(np.float32)
            bottom_right = src[
                iy1[rows, None], ix1[None, :]].astype(np.float32)
            top = top_left * (1.0 - fx_3d) + top_right * fx_3d
            bottom = bottom_left * (1.0 - fx_3d) + bottom_right * fx_3d
            view = blend[:end - start]
            np.add(top * (1.0 - fy_3d), bottom * fy_3d, out=view)
            np.floor(view + 0.5, out=view)
            dst[start:end] = np.clip(view, 0, 255).astype(np.uint8)


class AugmentPipeline:
    """Stateful, buffer-reusing augmentation pipeline.

    One instance is safe for one worker process; each worker builds its own
    instance so no locks or shared mutable state are required.
    """

    def __init__(self, config: AugmentConfig,
                 accountant: MemoryAccountant | None = None) -> None:
        self.config = config
        self.accountant = accountant or MemoryAccountant()
        self._output = np.empty(
            (config.target_h, config.target_w, 3), dtype=np.uint8)
        self._work_boxes = np.empty((0, 4), dtype=np.float64)
        self._work_mask = np.empty((0,), dtype=bool)

    def _ensure_box_buffers(self, max_boxes: int) -> None:
        if self._work_boxes.shape[0] < max_boxes:
            self._work_boxes = np.empty((max_boxes, 4), dtype=np.float64)
            self._work_mask = np.empty((max_boxes,), dtype=bool)

    def process(self, image: np.ndarray, boxes: np.ndarray,
                mask: np.ndarray, sample_index: int, base_seed: int):
        """Augment one sample and return (image, boxes, mask).

        Returned boxes and mask are freshly allocated per call, so the caller
        may retain them while this pipeline reuses its internal buffers.
        """
        cfg = self.config
        rng = sample_rng(base_seed, sample_index)
        src_h, src_w = image.shape[:2]
        max_boxes = boxes.shape[0]
        self._ensure_box_buffers(max_boxes)
        work_boxes = self._work_boxes[:max_boxes]
        work_mask = self._work_mask[:max_boxes]
        np.copyto(work_boxes, boxes)
        np.copyto(work_mask, mask)

        current = image
        cur_h, cur_w = src_h, src_w

        if rng.random() < cfg.crop_prob:
            area_frac = rng.uniform(cfg.crop_scale_min, cfg.crop_scale_max)
            aspect = np.exp(
                rng.uniform(np.log(cfg.crop_ratio_min),
                            np.log(cfg.crop_ratio_max)))
            crop_area = area_frac * src_h * src_w
            crop_w = int(
                np.clip(np.round(np.sqrt(crop_area * aspect)),
                        1, src_w))
            crop_h = int(
                np.clip(np.round(np.sqrt(crop_area / aspect)),
                        1, src_h))
            crop_x = int(rng.integers(0, src_w - crop_w + 1))
            crop_y = int(rng.integers(0, src_h - crop_h + 1))
            current = image[crop_y:crop_y + crop_h,
                            crop_x:crop_x + crop_w]
            cur_h, cur_w = crop_h, crop_w
            boxops.apply_crop(work_boxes, work_mask,
                              crop_x, crop_y, crop_w, crop_h)

        if rng.random() < cfg.flip_prob:
            current = current[:, ::-1]
            boxops.apply_hflip(work_boxes, cur_w)

        scale_x = rng.uniform(cfg.scale_min, cfg.scale_max)
        scale_y = rng.uniform(cfg.scale_min, cfg.scale_max)
        scaled_w = max(1, int(round(cur_w * scale_x)))
        scaled_h = max(1, int(round(cur_h * scale_y)))
        scaled = np.empty((scaled_h, scaled_w, 3), dtype=np.uint8)
        self.accountant.register(scaled)
        try:
            resize_bilinear_strip(current, scaled, self.accountant)
            boxops.apply_scale(work_boxes,
                               scaled_w / cur_w, scaled_h / cur_h)

            self._output.fill(cfg.fill)
            pad_x = int(round((cfg.target_w - scaled_w) / 2.0))
            pad_y = int(round((cfg.target_h - scaled_h) / 2.0))
            paste_x = max(0, pad_x)
            paste_y = max(0, pad_y)
            view_w = min(scaled_w, cfg.target_w - paste_x)
            view_h = min(scaled_h, cfg.target_h - paste_y)
            if view_w <= 0 or view_h <= 0:
                raise ValueError("scaled sample larger than target canvas")
            src_view = scaled[:view_h, :view_w]
            self._output[paste_y:paste_y + view_h,
                         paste_x:paste_x + view_w] = src_view
            boxops.apply_offset(work_boxes, paste_x, paste_y)
            np.clip(work_boxes[:, 0], 0.0, cfg.target_w,
                    out=work_boxes[:, 0])
            np.clip(work_boxes[:, 2], 0.0, cfg.target_w,
                    out=work_boxes[:, 2])
            np.clip(work_boxes[:, 1], 0.0, cfg.target_h,
                    out=work_boxes[:, 1])
            np.clip(work_boxes[:, 3], 0.0, cfg.target_h,
                    out=work_boxes[:, 3])
        finally:
            self.accountant.unregister(scaled)

        out_image = self._output.copy()
        out_boxes = work_boxes.copy()
        out_mask = work_mask.copy()
        return out_image, out_boxes, out_mask
