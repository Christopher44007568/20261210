"""Optional ctypes bridge to the compact C membership kernel."""

from __future__ import annotations

import ctypes
from pathlib import Path


class NativeKernel:
    def __init__(self, library_path: str | Path):
        library = ctypes.CDLL(str(library_path))
        self._contains = library.efano_contains
        self._contains.restype = ctypes.c_int
        self._contains.argtypes = [
            ctypes.c_uint64,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint64,
        ]

    def contains(
        self,
        count: int,
        low_bits: int,
        rank_stride: int,
        high_bit_length: int,
        maximum_value: int,
        query: int,
        low_words,
        high_words,
        rank_blocks,
    ) -> bool:
        result = self._contains(
            count,
            low_bits,
            rank_stride,
            high_bit_length,
            maximum_value,
            low_words.buffer_info()[0],
            high_words.buffer_info()[0],
            rank_blocks.buffer_info()[0],
            query,
        )
        return bool(result)


_LIBRARY_PATH = Path(__file__).with_name("libefano.so")

try:
    native_kernel = NativeKernel(_LIBRARY_PATH) if _LIBRARY_PATH.exists() else None
except OSError:
    native_kernel = None


class CtypesQuery:
    """Cached scalar query adapter for the ctypes kernel."""

    __slots__ = ("_function", "_fixed_arguments", "_pointers")

    def __init__(
        self,
        kernel: NativeKernel,
        *,
        count: int,
        low_bits: int,
        rank_stride: int,
        high_bit_length: int,
        maximum_value: int,
        low_words,
        high_words,
        rank_blocks,
    ):
        self._function = kernel._contains
        self._fixed_arguments = (
            count,
            low_bits,
            rank_stride,
            high_bit_length,
            maximum_value,
        )
        self._pointers = (
            low_words.buffer_info()[0],
            high_words.buffer_info()[0],
            rank_blocks.buffer_info()[0],
        )

    def contains(self, query: int) -> bool:
        return bool(
            self._function(
                *self._fixed_arguments,
                *self._pointers,
                query,
            )
        )
