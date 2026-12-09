"""Benchmark: chunked mixed-precision allreduce vs convert-all-then-communicate.

Both paths run over the same LocalTransport, paced with the standard
alpha-beta network model (see transport.py).  The gate fails unless, in the
same run:

* speedup vs baseline >= 35%
* extra working memory < 15% of the largest input tensor
* max deviation from the unified high-precision path <= 1e-6
"""
from __future__ import annotations

import sys
import time

import numpy as np

from mixed_collective import (
    DType,
    LocalTransport,
    Tensor,
    allreduce_sum,
    baseline_allreduce_sum,
    high_precision_sum,
)

NUMEL = 3_999_997            # odd, not a multiple of anything convenient
N_RANKS = 4
DTYPES = [DType.BF16, DType.FP16, DType.FP32, DType.FP32]
OUTPUT_DTYPE = np.float32    # declared result dtype (explicit, not silent)
BANDWIDTH_BPS = 1.0e9        # 8 Gbps effective link
LATENCY_S = 10e-6
REPEATS = 3
SPEEDUP_REQUIRED = 0.35
MEMORY_LIMIT = 0.15
TOL = 1e-6


def build_tensors() -> list[Tensor]:
    rng = np.random.default_rng(2026)
    tensors = []
    for rank, dtype in enumerate(DTYPES):
        values = rng.uniform(-1.0, 1.0, NUMEL).astype(np.float32)
        tensor = Tensor.from_float32(values, dtype)
        if rank == N_RANKS - 1:
            # non-contiguous producer: odd-length window of a larger buffer
            wide = np.empty(NUMEL + 8, np.float32)
            wide[:NUMEL] = tensor.storage
            tensor = Tensor(wide[4:4 + NUMEL], dtype)
        tensors.append(tensor)
    return tensors


def timed(fn, tensors, output_dtype):
    best = None
    for _ in range(REPEATS):
        transport = LocalTransport(bandwidth_bps=BANDWIDTH_BPS, latency_s=LATENCY_S)
        start = time.perf_counter()
        outs, stats = fn(tensors, transport=transport, output_dtype=output_dtype)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best[0]:
            best = (elapsed, outs, stats, transport)
    return best


def main() -> int:
    tensors = build_tensors()
    ref = high_precision_sum(tensors).astype(np.float64)
    base_t, base_outs, base_stats, base_tp = timed(
        baseline_allreduce_sum, tensors, OUTPUT_DTYPE
    )
    new_t, new_outs, new_stats, new_tp = timed(allreduce_sum, tensors, OUTPUT_DTYPE)

    base_dev = max(float(np.max(np.abs(o.reshape(-1) - ref))) for o in base_outs)
    new_dev = max(float(np.max(np.abs(o.reshape(-1) - ref))) for o in new_outs)
    speedup = 1.0 - new_t / base_t

    print(f"ranks={N_RANKS} numel={NUMEL} dtypes={[d.value for d in DTYPES]}")
    print(f"output dtype: {np.dtype(OUTPUT_DTYPE).name} (declared)")
    print(f"transport: bandwidth={BANDWIDTH_BPS / 1e9:.1f} GB/s "
          f"latency={LATENCY_S * 1e6:.0f} us")
    print()
    header = f"{'path':<28}{'time (s)':>10}{'wire MB':>10}{'working MB':>12}{'max dev':>12}"
    print(header)
    print(f"{'baseline (convert-all-f64)':<28}{base_t:>10.4f}"
          f"{base_tp.wire_bytes / 1e6:>10.1f}{base_stats.working_bytes / 1e6:>12.1f}"
          f"{base_dev:>12.3g}")
    print(f"{'chunked mixed-precision':<28}{new_t:>10.4f}"
          f"{new_tp.wire_bytes / 1e6:>10.1f}{new_stats.working_bytes / 1e6:>12.1f}"
          f"{new_dev:>12.3g}")
    print()
    print(f"speedup: {speedup:.1%} (required >= {SPEEDUP_REQUIRED:.0%})")
    print(f"working memory: {new_stats.working_fraction:.2%} of largest input "
          f"(limit {MEMORY_LIMIT:.0%})")
    print(f"max deviation vs high-precision path: {new_dev:.3g} (limit {TOL:g})")

    ok = (
        speedup >= SPEEDUP_REQUIRED
        and new_stats.working_fraction < MEMORY_LIMIT
        and new_dev <= TOL
    )
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
