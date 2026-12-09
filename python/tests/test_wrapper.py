#!/usr/bin/env python3
"""Stdlib-only contract tests for the conv2d ctypes binding."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from conv2d import Tensor, conv2d, version, Conv2DError  # noqa: E402
from conv2d.reference import reference_conv2d  # noqa: E402

LIB = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "build", "libconv2d.so"))


def rng_values(seed, count, scale=1.0):
    # Deterministic LCG so the tests need no NumPy.
    state = seed & 0xFFFFFFFF
    out = []
    for _ in range(count):
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        out.append((state / 0x7FFFFFFF * 2.0 - 1.0) * scale)
    return out


@unittest.skipUnless(os.path.exists(LIB), "build/libconv2d.so missing; run ./build.sh")
class Conv2DWrapperTests(unittest.TestCase):
    def test_version(self):
        self.assertEqual(version(), "1.0.0")

    def _check_case(self, name, x_shape, w_shape, *, stride=1, padding=0,
                    dilation=1, bias=False, seed=1):
        xn = 1
        for s in x_shape:
            xn *= s
        wn = 1
        for s in w_shape:
            wn *= s
        xvals = rng_values(seed, xn, 0.8)
        wvals = rng_values(seed + 1, wn, 0.5)
        bvals = rng_values(seed + 2, w_shape[0], 0.1) if bias else None

        x = Tensor(x_shape, xvals)
        w = Tensor(w_shape, wvals)
        b = Tensor((w_shape[0],), bvals) if bias else None
        y = conv2d(x, w, stride=stride, padding=padding, dilation=dilation,
                  bias=b, threads=1)
        self.assertEqual(len(y.shape), 4, name)
        ref, ref_shape = reference_conv2d(
            xvals, x_shape, wvals, w_shape, stride=stride, padding=padding,
            dilation=dilation, bias=bvals)
        self.assertEqual(y.shape, ref_shape, f"{name}: shape {y.shape} vs "
                                              f"ref {ref_shape}")
        got = y.data.tolist()
        worst = max(abs(a - b) for a, b in zip(got, ref)) if ref else 0.0
        self.assertLessEqual(worst, 1e-5,
                             f"{name}: max err {worst:.3e} > 1e-5")
        # Every output must be finite (no missing tail writes).
        self.assertTrue(all(math.isfinite(v) for v in got), name)
        return y, got, ref

    def test_3x3_pad1(self):
        self._check_case("3x3 pad1", (1, 6, 7), (1, 3, 3), padding=1)

    def test_kernels_and_strides(self):
        for kh, kw in ((1, 1), (2, 2), (3, 5), (5, 3), (5, 5)):
            self._check_case(f"k{kh}x{kw}", (1, 11, 13), (1, kh, kw),
                             padding=(kh // 2, kw // 2), seed=kh * 7 + kw)
        self._check_case("stride2", (2, 12, 12), (2, 3, 3), stride=2,
                         padding=1, bias=True)
        self._check_case("stride(1,2)", (1, 10, 14), (1, 3, 3),
                         stride=(1, 2), padding=(1, 1))

    def test_dilation(self):
        self._check_case("dilation2", (1, 9, 9), (1, 3, 3), dilation=2,
                         padding=2)
        self._check_case("dilation(1,2)", (1, 8, 12), (1, 3, 3),
                         dilation=(1, 2), padding=(1, 2))

    def test_asymmetric_padding(self):
        self._check_case("asym", (1, 4, 6), (1, 3, 3),
                         padding=(1, 0, 2, 1))

    def test_multi_output_channels_and_batch(self):
        self._check_case("N2K4", (2, 5, 5), (4, 3, 3), padding=1, bias=True,
                         seed=99)

    def test_nested_lists_and_order(self):
        nested = [[[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]]]
        x = Tensor.from_nested(nested)
        w = Tensor.from_nested([[[0.0, 0.0, 0.0], [0.0, 1.0, 0.0],
                                 [0.0, 0.0, 0.0]]])
        y = conv2d(x, w, padding=1, threads=1)
        # Center delta with pad1 reproduces the input in fixed NCHW order.
        self.assertEqual(y.shape, (1, 1, 3, 3))
        self.assertEqual(y.data.tolist(), [float(v) for v in range(1, 10)])

    def test_empty_batch(self):
        x = Tensor((0, 1, 8, 8))
        w = Tensor((1, 3, 3))
        y = conv2d(x, w, padding=1)
        self.assertEqual(y.shape, (0, 1, 8, 8))
        self.assertEqual(len(y.data), 0)

    def test_repeatable(self):
        x = Tensor((1, 13, 17), rng_values(7, 13 * 17))
        w = Tensor((3, 3, 3), rng_values(8, 27, 0.5))
        y1 = conv2d(x, w, padding=1, threads=1)
        y2 = conv2d(x, w, padding=1, threads=0)
        self.assertEqual(y1.data.tolist(), y2.data.tolist())

    def test_bad_params(self):
        x = Tensor((1, 4, 4))
        w = Tensor((1, 3, 3))
        with self.assertRaises(Conv2DError):
            conv2d(x, w, stride=0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
