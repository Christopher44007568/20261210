"""High-precision reference and per-pixel Python baseline.

The reference uses exact rational arithmetic (``Fraction``) so it is
independent of the integer tricks used by the C++ kernel.  Every result is
rounded half-up, matching the required quantization semantics exactly.
"""

from fractions import Fraction

import numpy as np

ORDERS = ("RGB", "BGR", "RGBA", "BGRA")


def _channel_count(order):
    if order not in ORDERS:
        raise ValueError("order must be one of RGB, BGR, RGBA, BGRA")
    return 4 if order in ("RGBA", "BGRA") else 3


def _dtype(bits):
    if not 1 <= bits <= 16:
        raise ValueError("bit depths must be within [1, 16]")
    return np.uint8 if bits <= 8 else np.uint16


def _check_planes(planes, channels, in_bits, dtype):
    if len(planes) != channels:
        raise ValueError(f"expected {channels} planes, got {len(planes)}")
    height, width = planes[0].shape
    for index, plane in enumerate(planes):
        if plane.ndim != 2 or plane.shape != (height, width):
            raise ValueError("all planes must be 2D and share one shape")
        if plane.dtype != dtype:
            raise TypeError("plane dtype does not match in_bits")
        if np.any(plane > (1 << in_bits) - 1):
            # The kernel must refuse out-of-range samples instead of clamping.
            raise ValueError(
                f"plane {index} contains a sample above {in_bits}-bit max"
            )


def reference_planar_to_interleaved(planes, order="RGB", in_bits=8,
                                    out_bits=8):
    """Exact Fraction-based ground truth for planar -> interleaved conversion."""
    channels = _channel_count(order)
    in_dtype = _dtype(in_bits)
    out_dtype = _dtype(out_bits)
    planes = [np.asarray(p, dtype=in_dtype) for p in planes]
    height, width = planes[0].shape
    _check_planes(planes, channels, in_bits, in_dtype)

    in_max = (1 << in_bits) - 1
    out_max = (1 << out_bits) - 1
    ratio = Fraction(out_max, in_max) if in_bits != out_bits else None

    output = np.empty((height, width * channels), dtype=out_dtype)

    if order in ("RGB", "RGBA"):
        plane_index = list(range(channels))
    else:  # BGR / BGRA swap R and B, alpha stays last.
        plane_index = [2, 1, 0] + ([3] if channels == 4 else [])

    for y in range(height):
        for x in range(width):
            for c in range(channels):
                value = int(planes[plane_index[c]][y, x])
                if ratio is None:
                    quantized = value
                else:
                    exact = Fraction(value) * ratio
                    # Round half up: floor(q + 1/2).
                    quantized = (exact.numerator * 2 + exact.denominator) // (
                        2 * exact.denominator
                    )
                output[y, x * channels + c] = quantized
    return output


def python_per_pixel(planes, order="RGB", in_bits=8, out_bits=8):
    """Plain per-pixel Python loop used as the speed baseline.

    Deliberately avoids vectorization.  Quantization stays exact integer
    arithmetic so this measures interpreter overhead, not numeric shortcuts.
    """
    channels = _channel_count(order)
    in_dtype = _dtype(in_bits)
    out_dtype = _dtype(out_bits)
    planes = [np.asarray(p, dtype=in_dtype) for p in planes]
    height, width = planes[0].shape
    _check_planes(planes, channels, in_bits, in_dtype)

    in_max = (1 << in_bits) - 1
    out_max = (1 << out_bits) - 1
    half = in_max // 2
    output = np.empty((height, width * channels), dtype=out_dtype)

    if order in ("RGB", "RGBA"):
        plane_index = list(range(channels))
    else:
        plane_index = [2, 1, 0] + ([3] if channels == 4 else [])

    for y in range(height):
        for x in range(width):
            for c in range(channels):
                value = int(planes[plane_index[c]][y, x])
                if in_bits == out_bits:
                    quantized = value
                else:
                    quantized = (value * out_max + half) // in_max
                output[y, x * channels + c] = quantized
    return output
