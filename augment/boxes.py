"""Detection-box (xyxy) geometry helpers.

All transforms operate in place on a float64 ``(M, 4)`` box array and keep
the boolean validity mask in sync with the image transform.  Boxes are never
dropped for being small: validity is based solely on the post-transform
geometry, so sub-pixel boxes survive exactly as the reference semantics
require.
"""

from __future__ import annotations

import numpy as np


def apply_crop(boxes: np.ndarray, mask: np.ndarray,
               x0: int, y0: int, width: int, height: int) -> None:
    """Translate boxes into crop coordinates and clip to the crop window."""
    if not mask.any():
        return
    active = np.where(mask)[0]
    x1 = boxes[active, 0] - x0
    y1 = boxes[active, 1] - y0
    x2 = boxes[active, 2] - x0
    y2 = boxes[active, 3] - y0
    np.maximum(x1, 0.0, out=x1)
    np.maximum(y1, 0.0, out=y1)
    np.minimum(x2, float(width), out=x2)
    np.minimum(y2, float(height), out=y2)
    boxes[active, 0] = x1
    boxes[active, 1] = y1
    boxes[active, 2] = x2
    boxes[active, 3] = y2
    still_valid = (x2 > x1) & (y2 > y1)
    mask[active[~still_valid]] = False


def apply_hflip(boxes: np.ndarray, width: int) -> None:
    """Mirror boxes around the vertical axis of an image of ``width``."""
    x1 = boxes[:, 0].copy()
    x2 = boxes[:, 2].copy()
    boxes[:, 0] = width - x2
    boxes[:, 2] = width - x1


def apply_scale(boxes: np.ndarray, scale_x: float, scale_y: float) -> None:
    boxes[:, 0] *= scale_x
    boxes[:, 2] *= scale_x
    boxes[:, 1] *= scale_y
    boxes[:, 3] *= scale_y


def apply_offset(boxes: np.ndarray, pad_x: int, pad_y: int) -> None:
    boxes[:, 0] += pad_x
    boxes[:, 2] += pad_x
    boxes[:, 1] += pad_y
    boxes[:, 3] += pad_y


def valid_count(mask: np.ndarray) -> int:
    return int(mask.sum())
