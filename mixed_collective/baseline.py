"""Baseline path: convert every tensor to float64 up front, then communicate.

This mirrors the "先整体转换再通信" strategy the new layer is compared
against.  It is also, numerically, the unified high-precision path: every
contribution is widened to float64 before any arithmetic.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dtypes import decode_full_f64
from .engine import _validate
from .tensor import Tensor
from .transport import LocalTransport


@dataclass
class BaselineStats:
    n_ranks: int
    numel: int
    working_bytes: int
    max_input_bytes: int
    wire_bytes: int


def baseline_allreduce_sum(
    tensors: list[Tensor],
    transport: LocalTransport | None = None,
    output_dtype: np.dtype = np.float64,
) -> tuple[list[np.ndarray], BaselineStats]:
    transport = transport if transport is not None else LocalTransport()
    output_dtype = np.dtype(output_dtype)
    n_ranks = len(tensors)
    numel = _validate(tensors)
    max_input = max((t.nbytes for t in tensors), default=0)
    outs = [np.empty(t.shape, output_dtype) for t in tensors]
    if numel == 0:
        return outs, BaselineStats(n_ranks, 0, 0, max_input, transport.wire_bytes)

    # 1) convert everything to float64 first (full-tensor temporaries)
    converted = [decode_full_f64(t.storage, t.dtype) for t in tensors]

    # 2) communicate float64 and accumulate in fixed rank order
    acc = np.zeros(numel, np.float64)
    for rank in range(n_ranks):
        arrivals = transport.exchange([(rank, converted[rank])])
        for _, payload in sorted(arrivals, key=lambda item: item[0]):
            np.add(acc, payload, out=acc)

    # 3) broadcast the result
    result = acc if output_dtype == np.float64 else acc.astype(output_dtype)
    for rank in range(n_ranks):
        transport.deliver(rank, result, 0)
        outs[rank].reshape(-1)[:] = result

    transport.flush()
    working = 8 * numel * n_ranks + 8 * numel + result.nbytes
    return outs, BaselineStats(n_ranks, numel, working, max_input, transport.wire_bytes)
