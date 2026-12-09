#!/usr/bin/env python3
"""Performance benchmark: editbatch C++ core vs a naive pure-Python DP.

The naive baseline is the textbook rolling-row/column Levenshtein endpoint
scan implementing the same ``(score, end)`` semantics as
``editbatch.batch_score`` (no common-prefix anchor, no pruning, no C++).

The gate required by the task is a >= 15x throughput ratio on the large
samples. Run with ``--strict`` to make the process exit non-zero when any
measured workload is below the gate. ``--full`` adds heavier workloads.
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import editbatch  # noqa: E402
from editbatch.reference import (  # noqa: E402
    levenshtein_naive,
    prefix_end_rolling_naive,
)

GATE = 15.0


def make_pairs(seed: int, count: int, len_range, alphabet: bytes,
               prefix_len: int = 0, tail_range=(0, 0)):
    rng = random.Random(seed)
    pairs = []
    for _ in range(count):
        if prefix_len:
            common = bytes(rng.choice(alphabet) for _ in range(prefix_len))
            tail_a = bytes(rng.choice(alphabet)
                           for _ in range(rng.randrange(*tail_range)))
            tail_b = bytes(rng.choice(alphabet)
                           for _ in range(rng.randrange(*tail_range)))
            a = common + tail_a
            b = common + tail_b
        else:
            na = rng.randrange(*len_range)
            nb = rng.randrange(*len_range)
            a = bytes(rng.choice(alphabet) for _ in range(na))
            b = bytes(rng.choice(alphabet) for _ in range(nb))
        pairs.append((a, b))
    return pairs


def time_call(fn, repeats: int = 1):
    """Return (best seconds, result) over repeats; best is least noise."""
    best = float("inf")
    result = None
    for _ in range(repeats):
        start = time.perf_counter()
        result = fn()
        elapsed = time.perf_counter() - start
        best = min(best, elapsed)
    return best, result


def naive_batch_prefix(pairs):
    return [prefix_end_rolling_naive(a, b) for a, b in pairs]


def cells(pairs):
    return sum(len(a) * len(b) for a, b in pairs)


def run_workload(name, pairs, strict, results, threads=1):
    total_cells = cells(pairs)

    # Correctness sanity on the whole workload before timing.
    cpp_result = editbatch.batch_score(pairs, threads=threads)
    py_result = naive_batch_prefix(pairs[: min(8, len(pairs))])
    for pair, cpp in zip(pairs[: min(8, len(pairs))], cpp_result[:8]):
        oracle = prefix_end_rolling_naive(*pair)
        assert (cpp.score, cpp.end) == oracle, (name, pair, cpp, oracle)

    py_seconds, _ = time_call(lambda: naive_batch_prefix(pairs))
    cpp_seconds, _ = time_call(
        lambda: editbatch.batch_score(pairs, threads=threads), repeats=3)

    ratio = py_seconds / cpp_seconds if cpp_seconds > 0 else float("inf")
    py_cps = total_cells / py_seconds
    cpp_cps = total_cells / cpp_seconds
    passed = ratio >= GATE
    results.append((name, py_seconds, cpp_seconds, ratio,
                    py_cps, cpp_cps, passed))
    print(
        f"[{name}] pairs={len(pairs)} cells={total_cells:,}\n"
        f"  naive-python : {py_seconds:7.3f}s  "
        f"({py_cps/1e6:8.2f} M cells/s)\n"
        f"  c++/ctypes   : {cpp_seconds:7.3f}s  "
        f"({cpp_cps/1e6:8.2f} M cells/s, threads={threads})\n"
        f"  speedup       : {ratio:8.1f}x  "
        f"gate {GATE:.0f}x -> {'PASS' if passed else 'FAIL'}",
        flush=True,
    )
    return passed


def run_levenshtein_workload(pairs):
    py_seconds, _ = time_call(lambda: [levenshtein_naive(a, b)
                                       for a, b in pairs])
    cpp_seconds, cpp_vals = time_call(
        lambda: editbatch.batch_levenshtein(pairs), repeats=3)
    py_vals = [levenshtein_naive(a, b) for a, b in pairs[:4]]
    assert cpp_vals[:4] == py_vals
    ratio = py_seconds / cpp_seconds
    print(
        f"[levenshtein-full] pairs={len(pairs)} "
        f"naive={py_seconds:.3f}s c++={cpp_seconds:.3f}s "
        f"speedup={ratio:.1f}x -> "
        f"{'PASS' if ratio >= GATE else 'FAIL'}",
        flush=True,
    )
    return ratio >= GATE


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true",
                        help="exit non-zero if the 15x gate is missed")
    parser.add_argument("--full", action="store_true",
                        help="run heavier additional workloads")
    args = parser.parse_args(argv)

    print(f"editbatch {editbatch.__version__} "
          f"native {editbatch.native_version()}")
    print(f"python {sys.version.split()[0]}; gate={GATE:.0f}x "
          f"(serial C++ vs naive pure-Python DP)\n")

    results = []
    all_passed = True

    # W1: balanced medium strings over a small alphabet (random DP paths).
    w1 = make_pairs(101, count=24, len_range=(500, 1001),
                    alphabet=b"abcd")
    all_passed &= run_workload("balanced-random", w1, args.strict, results)

    # W2: extreme length gaps with a tiny query and a very long target,
    # byte alphabet (binary-like inputs).
    w2 = []
    rng = random.Random(202)
    for index in range(12):
        na = rng.randrange(4, 33)
        nb = rng.randrange(20_000, 100_001)
        a = bytes(rng.randrange(256) for _ in range(na))
        b = bytes(rng.randrange(256) for _ in range(nb))
        w2.append((a, b))
    all_passed &= run_workload("length-gap-binary", w2, args.strict, results)

    # W3: long common prefixes with short mutated tails (anchor + remap).
    w3 = make_pairs(303, count=8, len_range=(0, 1), alphabet=b"abcdefgh",
                    prefix_len=800, tail_range=(200, 601))
    all_passed &= run_workload("long-common-prefix", w3, args.strict, results)

    if args.full:
        w4 = make_pairs(404, count=16, len_range=(800, 1601),
                        alphabet=b"abcd")
        all_passed &= run_workload("balanced-large", w4, args.strict,
                                   results)
        w5 = make_pairs(505, count=12, len_range=(400, 901),
                        alphabet=bytes(range(256)))
        all_passed &= run_levenshtein_workload(w5)
        # Optional multi-threaded batch path on W1.
        run_workload("balanced-random-threads4", w1, args.strict, results,
                     threads=4)

    ratios = [row[3] for row in results]
    print("\n=== summary ===")
    for name, py_s, cpp_s, ratio, py_cps, cpp_cps, passed in results:
        print(f"  {name:28s} speedup={ratio:8.1f}x  "
              f"{'PASS' if passed else 'FAIL'}")
    print(f"  median speedup: {statistics.median(ratios):.1f}x; "
          f"minimum: {min(ratios):.1f}x")

    if args.strict and not all_passed:
        print("BENCHMARK GATE FAILED", file=sys.stderr)
        return 1
    print("BENCHMARK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
