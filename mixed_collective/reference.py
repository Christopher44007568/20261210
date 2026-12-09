"""Independent high-precision reference used by tests and benchmarks."""
from __future__ import annotations

import numpy as np

from .dtypes import decode_full_f64
from .tensor import Tensor


def high_precision_sum(tensors: list[Tensor]) -> np.ndarray:
    """Sum all contributions in extended precision (long double), C-order."""
    numels = {t.numel for t in tensors}
    if len(numels) != 1:
        raise ValueError("ranks disagree on element count")
    numel = numels.pop()
    acc = np.zeros(numel, dtype=np.longdouble)
    for tensor in tensors:
        acc += decode_full_f64(tensor.storage, tensor.dtype).astype(np.longdouble)
    return acc
