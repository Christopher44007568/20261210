"""conv2d - zero-dependency Python binding for the C++ 2D convolution kernel.

The native library ``build/libconv2d.so`` is built by ``./build.sh``.
Only the Python standard library is required (``ctypes`` + ``array``);
NumPy arrays are accepted as well when NumPy is available.

Coordinate convention matches ``include/conv2d/conv2d.h``:
NCHW input ``[N, C, H, W]``, weight ``[K, C, KH, KW]`` (cross-correlation,
zero padding), output ``[N, K, OH, OW]``.
"""
from __future__ import annotations

import array
import ctypes
import os
from typing import Sequence

__version__ = "1.0.0"

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class Conv2DError(RuntimeError):
    pass


class Conv2DParams(ctypes.Structure):
    _fields_ = [
        ("batch", ctypes.c_int),
        ("channels_in", ctypes.c_int),
        ("channels_out", ctypes.c_int),
        ("height", ctypes.c_int),
        ("width", ctypes.c_int),
        ("kernel_h", ctypes.c_int),
        ("kernel_w", ctypes.c_int),
        ("stride_h", ctypes.c_int),
        ("stride_w", ctypes.c_int),
        ("dilation_h", ctypes.c_int),
        ("dilation_w", ctypes.c_int),
        ("pad_top", ctypes.c_int),
        ("pad_bottom", ctypes.c_int),
        ("pad_left", ctypes.c_int),
        ("pad_right", ctypes.c_int),
        ("has_bias", ctypes.c_int),
        ("threads", ctypes.c_int),
    ]


def _lib_path() -> str:
    env = os.environ.get("CONV2D_LIB")
    if env:
        return env
    return os.path.join(_REPO_ROOT, "build", "libconv2d.so")


def _load_lib() -> ctypes.CDLL:
    path = _lib_path()
    if not os.path.exists(path):
        raise Conv2DError(
            f"native library not found at {path}; run ./build.sh first "
            "(or set CONV2D_LIB)")
    lib = ctypes.CDLL(path)
    lib.conv2d_version.restype = ctypes.c_char_p
    lib.conv2d_output_dims.argtypes = [
        ctypes.POINTER(Conv2DParams), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
    ]
    lib.conv2d_output_dims.restype = ctypes.c_int
    for name in ("conv2d_forward_f32", "conv2d_forward_f64"):
        getattr(lib, name).argtypes = [
            ctypes.POINTER(Conv2DParams), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        getattr(lib, name).restype = ctypes.c_int
    return lib


_LIB: ctypes.CDLL | None = None


def lib() -> ctypes.CDLL:
    global _LIB
    if _LIB is None:
        _LIB = _load_lib()
    return _LIB


def version() -> str:
    return lib().conv2d_version().decode("ascii")


class Tensor:
    """Small dense NCHW/NKHW tensor backed by a standard-library array.

    ``dtype`` is ``"f"`` (float32, default) or ``"d"`` (float64).
    """

    __slots__ = ("shape", "data", "dtype")

    def __init__(self, shape: Sequence[int], data: Sequence[float] | None = None,
                 dtype: str = "f"):
        shape = tuple(int(s) for s in shape)
        if any(s < 0 for s in shape):
            raise ValueError("shape entries must be non-negative")
        self.shape = shape
        self.dtype = dtype
        count = 1
        for s in shape:
            count *= s
        if data is None:
            self.data = array.array(dtype, [0.0]) * count
        else:
            self.data = array.array(dtype, (float(v) for v in data))
            if len(self.data) != count:
                raise ValueError(
                    f"data length {len(self.data)} != shape {shape} "
                    f"({count} elements)")

    @classmethod
    def from_nested(cls, nested, dtype: str = "f") -> "Tensor":
        """Build a tensor from nested lists/tuples; shape is inferred."""
        shape: list[int] = []
        cur = nested
        while isinstance(cur, (list, tuple)):
            shape.append(len(cur))
            if len(cur) == 0:
                break
            cur = cur[0]
        flat: list[float] = []

        def walk(node):
            if isinstance(node, (list, tuple)):
                for child in node:
                    walk(child)
            else:
                flat.append(float(node))

        walk(nested)
        return cls(shape, flat, dtype=dtype)

    def to_list(self):
        return self.data.tolist()


def _as_tensor(obj, dtype: str) -> Tensor:
    if isinstance(obj, Tensor):
        if obj.dtype != dtype:
            return Tensor(obj.shape, obj.data.tolist(), dtype=dtype)
        return obj
    if isinstance(obj, array.array):
        native = "d" if obj.typecode == "d" else "f"
        if native == dtype:
            return _TensorFromArray((len(obj),), obj, dtype)
        return Tensor((len(obj),), obj.tolist(), dtype=dtype)
    # NumPy arrays (optional dependency) or any object exposing shape +
    # tobytes: normalize through the standard-library array module.
    shape = getattr(obj, "shape", None)
    if shape is not None and hasattr(obj, "tobytes"):
        import numpy as np  # lazy, optional

        arr = np.ascontiguousarray(obj)
        if arr.dtype == np.float64:
            dtype = "d"
        elif arr.dtype != np.float32:
            arr = arr.astype(np.float32)
            dtype = "f"
        buf = array.array(dtype)
        buf.frombytes(arr.tobytes())
        return _TensorFromArray(tuple(int(s) for s in arr.shape), buf, dtype)
    raise TypeError(
        "input must be a conv2d.Tensor, a numpy ndarray, or an array.array")


class _TensorFromArray(Tensor):
    """Tensor wrapping an existing array.array without copying."""

    __slots__ = ()

    def __init__(self, shape, data: array.array, dtype: str):
        self.shape = tuple(shape)
        self.data = data
        self.dtype = dtype



def _pair(value, name: str) -> tuple[int, int]:
    if isinstance(value, int):
        return int(value), int(value)
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return int(value[0]), int(value[1])
    raise ValueError(f"{name} must be an int or a (h, w) pair")


def _padding4(padding) -> tuple[int, int, int, int]:
    if isinstance(padding, int):
        return padding, padding, padding, padding
    if isinstance(padding, (tuple, list)):
        if len(padding) == 1:
            p = int(padding[0])
            return p, p, p, p
        if len(padding) == 2:
            ph, pw = int(padding[0]), int(padding[1])
            return ph, ph, pw, pw
        if len(padding) == 4:
            return tuple(int(p) for p in padding)  # type: ignore[return-value]
    raise ValueError("padding must be int, (ph,pw), or (top,bottom,left,right)")


def _buffer_addr(arr: array.array, c_type):
    """Return (address, keepalive ctypes array) for an array.array."""
    if len(arr) == 0:
        return 0, None
    ca = (c_type * len(arr)).from_buffer(arr)
    return ctypes.cast(ca, ctypes.c_void_p).value, ca


def conv2d(input, weight, *, stride=1, padding=0, dilation=1, bias=None,
           threads=0, output: Tensor | None = None) -> Tensor:
    """Run 2D cross-correlation.

    ``input`` is a Tensor with shape ``(N, H, W)`` (single channel) or
    ``(N, C, H, W)``; ``weight`` has shape ``(K, KH, KW)`` (C=1) or
    ``(K, C, KH, KW)``. Returns a Tensor of shape ``(N, K, OH, OW)``.
    """
    inp = _as_tensor(input, "f")
    wgt = _as_tensor(weight, "f")
    if inp.dtype != wgt.dtype:
        raise ValueError("input and weight dtypes must match")
    dtype = inp.dtype
    c_type = ctypes.c_double if dtype == "d" else ctypes.c_float
    fn_name = "conv2d_forward_f64" if dtype == "d" else "conv2d_forward_f32"

    if len(inp.shape) == 3:
        N, H, W = inp.shape
        C = 1
    elif len(inp.shape) == 4:
        N, C, H, W = inp.shape
    else:
        raise ValueError("input shape must be (N,H,W) or (N,C,H,W)")

    if len(wgt.shape) == 3:
        K, KH, KW = wgt.shape
        if C != 1:
            raise ValueError("3D weight implies channels_in=1")
    elif len(wgt.shape) == 4:
        K, WC, KH, KW = wgt.shape
        if WC != C:
            raise ValueError(f"weight channels_in={WC} != input C={C}")
    else:
        raise ValueError("weight shape must be (K,KH,KW) or "
                         "(K,C,KH,KW)")

    sh, sw = _pair(stride, "stride")
    dh, dw = _pair(dilation, "dilation")
    pt, pb, pl, pr = _padding4(padding)

    bias_arr = None
    if bias is not None:
        bias_t = _as_tensor(bias, dtype)
        if bias_t.shape != (K,):
            raise ValueError(f"bias must have shape ({K},), got "
                              f"{bias_t.shape}")
        bias_arr = bias_t.data

    params = Conv2DParams(
        batch=N, channels_in=C, channels_out=K, height=H, width=W,
        kernel_h=KH, kernel_w=KW, stride_h=sh, stride_w=sw,
        dilation_h=dh, dilation_w=dw, pad_top=pt, pad_bottom=pb,
        pad_left=pl, pad_right=pr, has_bias=1 if bias_arr is not None else 0,
        threads=int(threads))

    oh_p = ctypes.c_int()
    ow_p = ctypes.c_int()
    rc = lib().conv2d_output_dims(ctypes.byref(params), ctypes.byref(oh_p),
                                  ctypes.byref(ow_p))
    if rc != 0:
        raise Conv2DError(f"conv2d_output_dims failed with status {rc}")
    OH, OW = oh_p.value, ow_p.value
    out_shape = (N, K, OH, OW)
    out_count = N * K * OH * OW

    if output is not None:
        if output.shape != out_shape or output.dtype != dtype:
            raise ValueError(
                f"output must be Tensor shape {out_shape} dtype {dtype}")
        out_arr = output.data
        if len(out_arr) != out_count:
            raise ValueError("output buffer size mismatch")
        result = output
    else:
        out_arr = array.array(dtype, [0.0]) * out_count
        result = _TensorFromArray(out_shape, out_arr, dtype)

    in_addr, in_keep = _buffer_addr(inp.data, c_type)
    w_addr, w_keep = _buffer_addr(wgt.data, c_type)
    out_addr, out_keep = _buffer_addr(out_arr, c_type)
    if bias_arr is not None:
        b_addr, b_keep = _buffer_addr(bias_arr, c_type)
    else:
        b_addr, b_keep = None, None

    rc = getattr(lib(), fn_name)(
        ctypes.byref(params), ctypes.c_void_p(in_addr),
        ctypes.c_void_p(w_addr), ctypes.c_void_p(b_addr),
        ctypes.c_void_p(out_addr))
    # Keep ctypes arrays alive until the call has returned.
    del in_keep, w_keep, out_keep, b_keep
    if rc != 0:
        raise Conv2DError(f"{fn_name} failed with status {rc}")
    return result


__all__ = ["Tensor", "Conv2DError", "conv2d", "version", "lib"]
