"""Explicit accounting of temporary (scratch) memory.

Only pipeline-internal scratch buffers flow through the accountant.  Input
samples and the per-sample result arrays delivered to the caller are payload,
not temporary memory, and are deliberately excluded.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import numpy as np


def nbytes(array: np.ndarray) -> int:
    return int(array.size) * int(array.dtype.itemsize)


class MemoryAccountant:
    """Tracks the live and peak byte size of registered scratch arrays."""

    def __init__(self) -> None:
        self._live = 0
        self._peak = 0

    @property
    def live_bytes(self) -> int:
        return self._live

    @property
    def peak_bytes(self) -> int:
        return self._peak

    def register(self, array: np.ndarray) -> np.ndarray:
        self._live += nbytes(array)
        if self._live > self._peak:
            self._peak = self._live
        return array

    def unregister(self, array: np.ndarray) -> None:
        self._live -= nbytes(array)

    @contextmanager
    def scratch(self, shape, dtype) -> Iterator[np.ndarray]:
        """Allocate a one-shot scratch array and release it on exit."""
        array = self.register(np.empty(shape, dtype=dtype))
        try:
            yield array
        finally:
            self.unregister(array)

    def reset(self) -> None:
        self._live = 0
        self._peak = 0
