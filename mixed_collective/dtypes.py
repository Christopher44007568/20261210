"""Dtype descriptors and exact conversion helpers.

The collective layer accepts BF16 / FP16 / FP32 payloads. NumPy has no
native bfloat16, so BF16 tensors are stored as raw ``uint16`` bits and
decoded to FP32 by bit shifting (an *exact* widening, never a truncation).
"""
from __future__ import annotations

import enum

import numpy as np


class DType(enum.Enum):
    BF16 = "bf16"
    FP16 = "fp16"
    FP32 = "fp32"


_STORAGE_DTYPE = {
    DType.BF16: np.dtype(np.uint16),   # raw bfloat16 bit pattern
    DType.FP16: np.dtype(np.float16),
    DType.FP32: np.dtype(np.float32),
}

_ITEMSIZE = {
    DType.BF16: 2,
    DType.FP16: 2,
    DType.FP32: 4,
}


def storage_dtype(dtype: DType) -> np.dtype:
    return _STORAGE_DTYPE[dtype]


def itemsize(dtype: DType) -> int:
    return _ITEMSIZE[dtype]


def decode_chunk_f32(storage_chunk: np.ndarray, dtype: DType, out: np.ndarray) -> np.ndarray:
    """Decode a native-format chunk into ``out`` (float32). Exact for all dtypes."""
    if dtype is DType.BF16:
        bits32 = storage_chunk.astype(np.uint32)
        bits32 <<= 16
        np.copyto(out, bits32.view(np.float32))
    elif dtype is DType.FP16:
        np.copyto(out, storage_chunk)  # float16 -> float32 is exact
    elif dtype is DType.FP32:
        np.copyto(out, storage_chunk)
    else:  # pragma: no cover - guarded by Tensor validation
        raise TypeError(f"unsupported dtype: {dtype!r}")
    return out


def encode_from_f32(values: np.ndarray, dtype: DType) -> np.ndarray:
    """Encode float32 values into the storage format of ``dtype``.

    BF16 encoding uses round-to-nearest-even. Used to build tensors and by
    tests; never used on the receive path of the collective itself.
    """
    values = np.ascontiguousarray(values, dtype=np.float32)
    if dtype is DType.BF16:
        bits = values.view(np.uint32)
        rounded = bits + ((bits >> 16) & 1) + np.uint32(0x7FFF)
        return (rounded >> 16).astype(np.uint16).reshape(values.shape)
    if dtype is DType.FP16:
        return values.astype(np.float16)
    if dtype is DType.FP32:
        return values.copy()
    raise TypeError(f"unsupported dtype: {dtype!r}")


def decode_full_f64(storage: np.ndarray, dtype: DType) -> np.ndarray:
    """Decode a whole tensor to float64 in C-order (the 'convert everything'
    step of the baseline path and the high-precision reference)."""
    if dtype is DType.BF16:
        bits32 = storage.astype(np.uint32)
        bits32 <<= 16
        return bits32.view(np.float32).astype(np.float64).reshape(-1)
    if dtype is DType.FP16:
        return storage.astype(np.float64).reshape(-1)
    if dtype is DType.FP32:
        return storage.astype(np.float64).reshape(-1)
    raise TypeError(f"unsupported dtype: {dtype!r}")
