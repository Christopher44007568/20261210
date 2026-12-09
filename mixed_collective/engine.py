"""Chunked mixed-precision allreduce.

Design invariants:

* Native wire format: every rank ships its chunk in its *own* dtype
  (BF16/FP16/FP32).  Widening any of these to FP32/FP64 is exact, so no
  truncation ever happens on the wire.
* Wider accumulation: partial sums live in a float64 accumulator.
* Deterministic: arrivals are re-ordered to a fixed rank order before
  accumulation, so the result bits and the per-element receive counts are
  independent of delivery order and of the input dtype mix.
* Bounded working memory: the tensor is processed in chunks whose staging
  cost stays below a fixed fraction of the largest input tensor.
* Empty tensors, non-contiguous layouts and odd lengths are handled by the
  same chunked path.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dtypes import DType, decode_chunk_f32
from .tensor import Tensor
from .transport import LocalTransport

#: Fraction of the largest input tensor that chunk working memory may use.
#: The engine targets 10% so the hard 15% limit always holds with margin.
_WORKING_FRACTION = 0.10


@dataclass
class AllreduceStats:
    n_ranks: int
    numel: int
    n_chunks: int
    chunk_elems: int
    working_bytes: int
    max_input_bytes: int
    wire_bytes: int

    @property
    def working_fraction(self) -> float:
        if self.max_input_bytes == 0:
            return 0.0
        return self.working_bytes / self.max_input_bytes


def _validate(tensors: list[Tensor]) -> int:
    if not tensors:
        raise ValueError("allreduce_sum needs at least one rank")
    numels = {t.numel for t in tensors}
    if len(numels) != 1:
        raise ValueError(
            f"ranks disagree on element count: {sorted(numels)}; "
            "partial/empty contributions are only supported when every rank is empty"
        )
    return numels.pop()


def allreduce_sum(
    tensors: list[Tensor],
    transport: LocalTransport | None = None,
    output_dtype: np.dtype = np.float64,
) -> tuple[list[np.ndarray], AllreduceStats]:
    """Sum-reduce ``tensors`` (one per rank) and broadcast the result.

    ``output_dtype`` is explicit (default float64); requesting float32 is a
    declared narrowing of the final result, never a silent truncation.
    """
    output_dtype = np.dtype(output_dtype)
    if output_dtype not in (np.dtype(np.float64), np.dtype(np.float32)):
        raise TypeError(f"unsupported output dtype: {output_dtype}")
    transport = transport if transport is not None else LocalTransport()
    n_ranks = len(tensors)
    numel = _validate(tensors)
    outs = [np.empty(t.shape, output_dtype) for t in tensors]
    max_input = max(t.nbytes for t in tensors)

    if numel == 0:
        return outs, AllreduceStats(n_ranks, 0, 0, 0, 0, max_input, transport.wire_bytes)

    # Working memory per chunked element, in bytes:
    #   4*n_ranks  fp32 decode stack (one row per rank)
    #   4*n_ranks  transport mailbox (worst case native itemsize is 4)
    #   8          float64 accumulator
    #  16          conversion temporaries / slack
    per_elem = 8 * n_ranks + 24
    budget = max(1, int(_WORKING_FRACTION * max_input))
    chunk = max(1, min(numel, budget // per_elem))
    working_bytes = per_elem * chunk

    stack = np.empty((n_ranks, chunk), np.float32)
    acc = np.empty(chunk, np.float64)
    result = np.empty(chunk, output_dtype)
    flat_outs = [out.reshape(-1) for out in outs]

    n_chunks = 0
    for start in range(0, numel, chunk):
        end = min(start + chunk, numel)
        width = end - start
        n_chunks += 1

        messages = []
        for rank, tensor in enumerate(tensors):
            piece = tensor.flat_chunk(start, end)
            messages.append((rank, piece))
        arrivals = transport.exchange(messages)
        arrivals.sort(key=lambda item: item[0])  # fixed rank order

        for rank, payload in arrivals:
            decode_chunk_f32(payload, tensors[rank].dtype, stack[rank][:width])
        np.sum(stack[:n_ranks, :width], axis=0, dtype=np.float64, out=acc[:width])

        # Declared output conversion (explicit output_dtype, never silent).
        np.copyto(result[:width], acc[:width], casting="unsafe")
        for rank in range(n_ranks):
            transport.deliver(rank, result[:width], start)
            flat_outs[rank][start:end] = result[:width]

    transport.flush()
    stats = AllreduceStats(
        n_ranks=n_ranks,
        numel=numel,
        n_chunks=n_chunks,
        chunk_elems=chunk,
        working_bytes=working_bytes,
        max_input_bytes=max_input,
        wire_bytes=transport.wire_bytes,
    )
    return outs, stats
