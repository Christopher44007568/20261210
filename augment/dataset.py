"""Synthetic object-detection dataset used as deterministic input.

Dataset generation has its own RNG (the dataset seed), independent of the
augmentation RNG (base seed + sample index).  Samples deliberately contain
small and sub-pixel-scale boxes so the small-object path is always exercised.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

import numpy as np

from .memory import nbytes

MAX_BOXES = 16


@dataclass
class Sample:
    index: int
    image: np.ndarray
    boxes: np.ndarray
    mask: np.ndarray
    labels: np.ndarray

    def payload_bytes(self) -> int:
        return (nbytes(self.image) + nbytes(self.boxes)
                + nbytes(self.mask) + nbytes(self.labels))


class SyntheticDetectionDataset:
    """Generates ``num_samples`` deterministic HWC uint8 detection samples."""

    def __init__(self, num_samples: int, seed: int = 20261210,
                 max_boxes: int = MAX_BOXES,
                 max_scale: float = 1.2) -> None:
        self.num_samples = int(num_samples)
        self.max_boxes = int(max_boxes)
        rng = np.random.default_rng(seed)
        size_grid = ((240, 320), (300, 400), (360, 480), (288, 384))
        self._samples: List[Sample] = []
        for index in range(self.num_samples):
            height, width = size_grid[index % len(size_grid)]
            row = np.linspace(0, 255, width, dtype=np.float32)
            col = np.linspace(0, 255, height, dtype=np.float32)[:, None]
            base = ((row + col) * 0.5).astype(np.float32)
            image = np.clip(
                base[..., None] + rng.normal(
                    0.0, 18.0, size=(height, width, 3)),
                0, 255).astype(np.uint8)

            boxes = np.zeros((self.max_boxes, 4), dtype=np.float64)
            mask = np.zeros((self.max_boxes,), dtype=bool)
            labels = np.full((self.max_boxes,), -1, dtype=np.int64)
            active = int(rng.integers(2, self.max_boxes))
            for box_index in range(active):
                bw = float(rng.uniform(2.0, width * 0.5))
                bh = float(rng.uniform(2.0, height * 0.5))
                x0 = float(rng.uniform(0.0, max(width - bw, 0.0)))
                y0 = float(rng.uniform(0.0, max(height - bh, 0.0)))
                boxes[box_index] = (x0, y0, x0 + bw, y0 + bh)
                mask[box_index] = True
                labels[box_index] = int(rng.integers(0, 5))
            self._samples.append(
                Sample(index, image, boxes, mask, labels))

        self.target_h = int(np.ceil(
            max(s.image.shape[0] for s in self._samples) * max_scale))
        self.target_w = int(np.ceil(
            max(s.image.shape[1] for s in self._samples) * max_scale))
        self.largest_sample_bytes = max(
            sample.payload_bytes() for sample in self._samples)

    def __len__(self) -> int:
        return self.num_samples

    def __getitem__(self, index: int) -> Sample:
        return self._samples[index]

    def __iter__(self):
        return iter(self._samples)
