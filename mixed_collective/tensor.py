"""Tensor wrapper: a numpy storage array plus an explicit dtype tag.

The storage may be non-contiguous (strided views, transposes) and may be
empty.  BF16 tensors store raw ``uint16`` bit patterns.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dtypes import DType, encode_from_f32, itemsize, storage_dtype


@dataclass
class Tensor:
    storage: np.ndarray
    dtype: DType

    def __post_init__(self) -> None:
        if not isinstance(self.dtype, DType):
            raise TypeError(f"unsupported dtype: {self.dtype!r}")
        expected = storage_dtype(self.dtype)
        actual = np.asarray(self.storage).dtype
        if actual != expected:
            raise TypeError(
                f"storage dtype {actual} does not match declared {self.dtype.value} "
                f"(expected {expected}); no silent re-interpretation is performed"
            )

    @classmethod
    def from_float32(cls, values: np.ndarray, dtype: DType) -> "Tensor":
        return cls(encode_from_f32(np.asarray(values, dtype=np.float32), dtype), dtype)

    @property
    def shape(self) -> tuple:
        return self.storage.shape

    @property
    def numel(self) -> int:
        return int(self.storage.size)

    @property
    def nbytes(self) -> int:
        return self.numel * itemsize(self.dtype)

    @property
    def is_empty(self) -> bool:
        return self.numel == 0

    @property
    def c_contiguous(self) -> bool:
        return bool(self.storage.flags.c_contiguous)

    def flat_chunk(self, start: int, end: int) -> np.ndarray:
        """Return the logical C-order elements [start, end) of the storage.

        Contiguous tensors return a zero-copy view; strided layouts return a
        chunk-sized copy (never a full-tensor copy).
        """
        if self.c_contiguous:
            return self.storage.reshape(-1)[start:end]
        return np.asarray(self.storage.flat[start:end])
