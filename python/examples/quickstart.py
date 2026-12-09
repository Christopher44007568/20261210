#!/usr/bin/env python3
"""Quick start for the conv2d Python binding (standard library only)."""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from conv2d import Tensor, conv2d  # noqa: E402
from conv2d.reference import reference_conv2d  # noqa: E402


def main():
    # A 1x5 grayscale image (single channel, batch 1).
    x = Tensor.from_nested([[[1.0, 2.0, 3.0, 4.0, 5.0]]])
    # 1x3 all-ones kernel with left=1/right=0 asymmetric padding.
    w = Tensor.from_nested([[[1.0, 1.0, 1.0]]])

    y = conv2d(x, w, padding=(0, 0, 1, 0), threads=1)
    print("output shape:", y.shape)
    print("output values:", [round(v, 6) for v in y.data.tolist()])

    ref, shape = reference_conv2d(
        x.data.tolist(), x.shape, w.data.tolist(), w.shape,
        padding=(0, 0, 1, 0))
    print("double ref  :", [round(v, 6) for v in ref], shape)
    assert y.shape == shape
    assert max(abs(a - b) for a, b in zip(y.data.tolist(), ref)) < 1e-5
    print("quickstart OK")


if __name__ == "__main__":
    main()
