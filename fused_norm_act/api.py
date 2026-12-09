"""Public Python API for the fused normalization + activation kernel."""

from __future__ import annotations

import numpy as np

from . import _kernel
from ._kernel import aux_bytes, aux_bytes_peak, reset_aux_peak  # re-exported

__all__ = [
    "fused_norm_act",
    "aux_bytes",
    "aux_bytes_peak",
    "reset_aux_peak",
]


def _as_1d_param(param, dtype, name: str):
    if param is None:
        return None
    arr = np.asarray(param)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be 1D, got shape {arr.shape}")
    if arr.dtype != dtype:
        arr = arr.astype(dtype)
    if not arr.flags["C_CONTIGUOUS"]:
        arr = np.ascontiguousarray(arr)
    return arr


def fused_norm_act(
    x: np.ndarray,
    weight: np.ndarray | None = None,
    bias: np.ndarray | None = None,
    activation: str = "gelu",
    eps: float = 1e-5,
    out: np.ndarray | None = None,
) -> np.ndarray:
    """Fused row-wise layer normalization + affine + activation.

    Parameters
    ----------
    x:
        Input array of shape (rows, cols), float32 or float64. Non-contiguous
        and strided views are handled directly; no private contiguous copy is
        made. The input is never modified.
    weight, bias:
        Optional per-column affine parameters (gamma, beta).
    activation:
        One of ``gelu``, ``relu``, ``silu``, ``tanh``, ``none``.
    eps:
        Numerical epsilon added to the variance. The variance itself is never
        floored, truncated or clipped.
    out:
        Optional preallocated output. Must not alias ``x``.

    Returns
    -------
    numpy.ndarray
        New array (or ``out``) with the same shape/dtype as ``x``. Empty
        inputs return an empty array without invoking the kernel.
    """
    if not isinstance(x, np.ndarray):
        x = np.asarray(x)
    if x.ndim != 2:
        raise ValueError(f"expected a 2D array, got shape {x.shape}")
    if x.dtype not in (np.float32, np.float64):
        raise ValueError(f"unsupported dtype {x.dtype}; expected float32 or float64")
    if not (0.0 <= eps < 1.0):
        raise ValueError("eps must satisfy 0 <= eps < 1")

    rows, cols = x.shape

    if out is None:
        out = np.empty_like(x)
    else:
        if out.shape != x.shape or out.dtype != x.dtype:
            raise ValueError(
                f"out must have shape {x.shape} and dtype {x.dtype}, "
                f"got {out.shape} / {out.dtype}"
            )

    # Defensive alias check in Python as well; the C++ kernel rejects overlap
    # independently so the guarantee does not rely on this layer.
    if rows and cols and np.shares_memory(x, out):
        raise ValueError("out must not share memory with the input x")

    # Empty tensors are a documented no-op and never touch native code.
    if rows == 0 or cols == 0:
        return out

    weight_arr = _as_1d_param(weight, x.dtype, "weight")
    bias_arr = _as_1d_param(bias, x.dtype, "bias")
    if weight_arr is not None and weight_arr.shape[0] != cols:
        raise ValueError(f"weight length {weight_arr.shape[0]} != cols {cols}")
    if bias_arr is not None and bias_arr.shape[0] != cols:
        raise ValueError(f"bias length {bias_arr.shape[0]} != cols {cols}")

    act_code = _kernel.activation_code(activation)
    dtype_code = _kernel.dtype_code(x.dtype)

    # Strides in *elements*, matching the C ABI. Negative strides are supported
    # by the kernel but NumPy arrays of this rank use positive row/col strides
    # in practice; pass whatever the array reports.
    in_strides = (x.strides[0] // x.itemsize, x.strides[1] // x.itemsize)
    out_strides = (out.strides[0] // out.itemsize, out.strides[1] // out.itemsize)

    def ptr(arr):
        return arr.ctypes.data if arr is not None else None

    _kernel.call_kernel(
        ptr(x),
        ptr(out),
        ptr(weight_arr),
        ptr(bias_arr),
        dtype_code,
        rows,
        cols,
        in_strides,
        out_strides,
        act_code,
        float(eps),
    )
    return out
