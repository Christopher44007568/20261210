"""Pure-Python double-precision reference for tiny conv2d cases.

This is intentionally simple and dependency-free; it is only used by the
Python contract tests to cross-check the ctypes binding on small shapes.
The authoritative differential suite lives in C++ (tests/acceptance.cpp).
"""
from __future__ import annotations

from typing import Sequence


def output_dims(h: int, w: int, kh: int, kw: int, sh: int, sw: int,
                dh: int, dw: int, pt: int, pb: int, pl: int, pr: int):
    def floor_div(a: int, b: int) -> int:
        q, r = divmod(a, b)
        if r != 0 and ((r < 0) != (b < 0)):
            q -= 1
        return q

    oh = max(0, floor_div(h + pt + pb - dh * (kh - 1) - 1, sh) + 1)
    ow = max(0, floor_div(w + pl + pr - dw * (kw - 1) - 1, sw) + 1)
    return oh, ow


def reference_conv2d(x: Sequence[float], x_shape, w: Sequence[float],
                    w_shape, *, stride=1, padding=0, dilation=1,
                    bias: Sequence[float] | None = None):
    """Return (y_flat_list, y_shape) using float64 Python arithmetic."""
    if isinstance(stride, int):
        sh = sw = stride
    else:
        sh, sw = stride
    if isinstance(dilation, int):
        dh = dw = dilation
    else:
        dh, dw = dilation
    if isinstance(padding, int):
        pt = pb = pl = pr = padding
    elif len(padding) == 2:
        ph, pw = padding
        pt = pb = ph
        pl = pr = pw
    else:
        pt, pb, pl, pr = padding

    if len(x_shape) == 3:
        n, h, wdt = x_shape
        c = 1
    else:
        n, c, h, wdt = x_shape
    if len(w_shape) == 3:
        k, kh, kw = w_shape
    else:
        k, wc, kh, kw = w_shape
        assert wc == c

    oh, ow = output_dims(h, wdt, kh, kw, sh, sw, dh, dw, pt, pb, pl, pr)

    def xin(ni, ci, iy, ix):
        if iy < 0 or iy >= h or ix < 0 or ix >= wdt:
            return 0.0
        return float(x[((ni * c + ci) * h + iy) * wdt + ix])

    def win(ki, ci, khi, kwi):
        return float(w[((ki * c + ci) * kh + khi) * kw + kwi])

    y = [0.0] * (n * k * oh * ow)
    for ni in range(n):
        for ki in range(k):
            for oy in range(oh):
                for ox in range(ow):
                    acc = float(bias[ki]) if bias is not None else 0.0
                    for ci in range(c):
                        for khi in range(kh):
                            iy = oy * sh + khi * dh - pt
                            for kwi in range(kw):
                                ix = ox * sw + kwi * dw - pl
                                acc += xin(ni, ci, iy, ix) * win(
                                    ki, ci, khi, kwi)
                    y[((ni * k + ki) * oh + oy) * ow + ox] = acc
    return y, (n, k, oh, ow)
