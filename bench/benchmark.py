"""Benchmark: incremental merge engine vs the complete-sort baseline.

Baseline mirrors the naive approach of fully re-sorting the accumulated
pooled sample at every block arrival plus a final whole-pool sort.
Reports wall-clock speedup and peak memory growth relative to the size of
the pooled sample (16 bytes per observation in the C representation).
"""
import argparse
import ctypes
import gc
import os
import random
import sys
import time
import tracemalloc

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ranktest import MannWhitneyStream
from ranktest.engine_c import build


def generate(n, k, seed=42, tie_ratio=0.0):
    rng = random.Random(seed)
    total_x = n // 2
    total_y = n - total_x
    x = [rng.randint(0, max(2, int(n * (1 - tie_ratio))))
         for _ in range(total_x)]
    y = [rng.randint(0, max(2, int(n * (1 - tie_ratio))))
         for _ in range(total_y)]
    blocks = [([], []) for _ in range(k)]
    for i, v in enumerate(x):
        blocks[i % k][0].append(v)
    for i, v in enumerate(y):
        blocks[i % k][1].append(v)
    return x, y, blocks


def time_stream(blocks, engine):
    gc.collect()
    t0 = time.perf_counter()
    stream = MannWhitneyStream(engine=engine)
    for xb, yb in blocks:
        stream.add_block(xb, yb)
    result = stream.result()
    return time.perf_counter() - t0, result


def time_stream_ingest_only(blocks):
    gc.collect()
    t0 = time.perf_counter()
    stream = MannWhitneyStream(engine="c")
    for xb, yb in blocks:
        stream.add_block(xb, yb)
    stream._engine.finalize()
    stream._engine.stats()
    return time.perf_counter() - t0, stream


def time_full_resort(blocks):
    """Same-language baseline: full qsort of every accumulated prefix.

    This is the textbook complete-sorting scheme the incremental engine
    replaces. It deliberately excludes Timsort's near-sorted-data shortcut.
    """
    lib = build()
    lib.rank_full_sort_once.restype = ctypes.c_int
    lib.rank_full_sort_once.argtypes = [
        ctypes.POINTER(ctypes.c_double), ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
    gc.collect()
    t0 = time.perf_counter()
    ax, ay = [], []
    for xb, yb in blocks:
        ax.extend(xb)
        ay.extend(yb)
        xarr = (ctypes.c_double * len(ax))(*ax)
        yarr = (ctypes.c_double * len(ay))(*ay)
        rc = lib.rank_full_sort_once(xarr, len(ax), yarr, len(ay))
        if rc:
            raise MemoryError("full sort baseline failed")
    return time.perf_counter() - t0, len(ax) + len(ay)


def time_baseline_with_hl(blocks):
    """Full-sort baseline that performs the identical end-to-end work:
    complete qsort of every prefix plus the HL interval at the end."""
    lib = build()
    lib.rank_full_sort_once.restype = ctypes.c_int
    lib.rank_full_sort_once.argtypes = [
        ctypes.POINTER(ctypes.c_double), ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
    gc.collect()
    t0 = time.perf_counter()
    ax, ay = [], []
    for xb, yb in blocks:
        ax.extend(xb)
        ay.extend(yb)
        xarr = (ctypes.c_double * len(ax))(*ax)
        yarr = (ctypes.c_double * len(ay))(*ay)
        rc = lib.rank_full_sort_once(xarr, len(ax), yarr, len(ay))
        if rc:
            raise MemoryError("full sort baseline failed")
    xs = sorted(ax)
    ys = sorted(ay)
    est = ctypes.c_double(); lo = ctypes.c_double(); hi = ctypes.c_double()
    lib.rank_hl_interval(
        (ctypes.c_double * len(xs))(*xs), len(xs),
        (ctypes.c_double * len(ys))(*ys), len(ys), ctypes.c_longlong(2000),
        ctypes.byref(est), ctypes.byref(lo), ctypes.byref(hi))
    return time.perf_counter() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--size", type=int, default=200000)
    ap.add_argument("-k", "--blocks", type=int, default=20)
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()

    x, y, blocks = generate(args.size, args.blocks)

    tracemalloc.start()
    t_stream, result = min(time_stream(blocks, "c") for _ in range(args.repeats))
    _, peak_stream = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    t_ingest_only, _ = min(
        (time_stream_ingest_only(blocks) for _ in range(args.repeats)),
        key=lambda z: z[0])
    t_baseline, n_obs = min(
        (time_full_resort(blocks) for _ in range(args.repeats)),
        key=lambda z: z[0])
    t_baseline_hl = min(time_baseline_with_hl(blocks)
                        for _ in range(args.repeats))

    # C-side storage: 16 bytes/cell + transient merge buffer of one run size.
    c_footprint = n_obs * 16
    largest_block = max(len(xb) + len(yb) for xb, yb in blocks)
    merge_overhead = largest_block * 16
    growth_pct = 100.0 * merge_overhead / c_footprint

    print("observations          : %d across %d blocks" % (n_obs, args.blocks))
    print("engine                : %s" % result.method)
    print("full-resort time (s)  : %.4f" % t_baseline)
    print("streaming time (s)    : %.4f" % t_stream)
    print("core speedup (sort)   : %.2fx" % (t_baseline / t_ingest_only))
    print("end-to-end speedup    : %.2fx" % (t_baseline_hl / t_stream))
    print("python peak (KiB)     : %.1f" % (peak_stream / 1024))
    print("merge buffer growth   : %.1f%% of pooled storage" % growth_pct)


if __name__ == "__main__":
    main()
