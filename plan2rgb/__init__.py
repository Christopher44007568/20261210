"""Planar -> interleaved RGB conversion backed by a C++ kernel."""

import numpy as np

from ._plan2rgb import planar_to_interleaved as _kernel
from .reference import python_per_pixel, reference_planar_to_interleaved

__all__ = [
    "planar_to_interleaved",
    "reference_planar_to_interleaved",
    "python_per_pixel",
]

ORDERS = ("RGB", "BGR", "RGBA", "BGRA")


def _dtype(bits):
    if not 1 <= bits <= 16:
        raise ValueError("bit depths must be within [1, 16]")
    return np.uint8 if bits <= 8 else np.uint16


def planar_to_interleaved(planes, out=None, order="RGB", in_bits=8,
                          out_bits=8):
    """Convert per-channel planes into an interleaved ``H x (W*C)`` image.

    Parameters
    ----------
    planes:
        Sequence of three (RGB/BGR) or four (RGBA/BGRA) ``H x W`` buffers.
        Items are ``uint8`` for bit depths <= 8, otherwise ``uint16``.
    out:
        Optional preallocated contiguous output buffer.  When omitted the
        kernel allocates one; no other auxiliary image-sized storage is used.
    order:
        One of ``"RGB"``, ``"BGR"``, ``"RGBA"``, ``"BGRA"``.
    in_bits, out_bits:
        Sample bit depths in ``[1, 16]``.  Rescaling uses exact round-half-up
        integer arithmetic; no approximation or clamping is performed.

    Returns
    -------
    numpy.ndarray
        The interleaved output (the same object as ``out`` when provided).

    Raises
    ------
    ValueError
        If shapes/strides are invalid or any input sample exceeds the
        declared input bit depth.
    """
    if order not in ORDERS:
        raise ValueError("order must be one of RGB, BGR, RGBA, BGRA")
    channels = 4 if order in ("RGBA", "BGRA") else 3
    in_dtype = _dtype(in_bits)
    out_dtype = _dtype(out_bits)

    prepared = []
    for plane in planes:
        plane = np.asarray(plane)
        if plane.dtype != in_dtype:
            raise TypeError(
                f"plane dtype {plane.dtype} does not match in_bits={in_bits}"
            )
        if not plane.flags.c_contiguous:
            plane = np.ascontiguousarray(plane)
        prepared.append(plane)
    if len(prepared) != channels:
        raise ValueError(f"expected {channels} planes, got {len(prepared)}")
    height, width = prepared[0].shape
    for plane in prepared:
        if plane.ndim != 2 or plane.shape != (height, width):
            raise ValueError("all planes must be 2D and share one shape")

    if out is None:
        return _kernel(prepared, None, order, in_bits, out_bits)

    expected = (height, width * channels)
    out = np.asarray(out)
    if out.dtype != out_dtype:
        raise TypeError(
            f"out dtype {out.dtype} does not match out_bits={out_bits}"
        )
    if not out.flags.c_contiguous:
        raise ValueError("out must be C-contiguous")
    if out.shape != expected:
        raise ValueError(
            f"out shape must be {expected}, got {out.shape}"
        )
    return _kernel(prepared, out, order, in_bits, out_bits)
