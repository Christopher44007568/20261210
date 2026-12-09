"""Throughput and auxiliary-memory benchmark for the C++ kernel."""

import sys
import time
import tracemalloc
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plan2rgb import planar_to_interleaved, python_per_pixel


def measure_time(fn, repeats=3):
    fn()  # warm-up
    start = time.perf_counter()
    for _ in range(repeats):
        fn()
    return (time.perf_counter() - start) / repeats


def main():
    height, width = 512, 768  # non-square, even/odd mix via other tests
    planes = [
        np.random.randint(0, 1024, size=(height, width), dtype=np.uint16)
        for _ in range(3)
    ]
    in_bits = out_bits = 10
    pixels = height * width

    # Baseline: per-pixel Python.  Keep it small enough to finish in time.
    baseline = python_per_pixel
    py_time = measure_time(
        lambda: baseline(planes, order="RGB", in_bits=in_bits,
                         out_bits=out_bits),
        repeats=1,
    )

    kernel = planar_to_interleaved
    cpp_time = measure_time(
        lambda: kernel(planes, order="RGB", in_bits=in_bits,
                       out_bits=out_bits),
        repeats=10,
    )

    speedup = py_time / cpp_time
    input_bytes = sum(p.nbytes for p in planes)

    # Memory: preallocated-output path should allocate nothing image-sized.
    out = np.empty((height, width * 3), dtype=np.uint16)
    tracemalloc.start()
    kernel(planes, out=out, order="RGB", in_bits=in_bits, out_bits=out_bits)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # Memory: output-allocating path; the output itself is required, not
    # auxiliary.  Anything beyond input+output counts as overhead.
    tracemalloc.start()
    result = kernel(planes, order="RGB", in_bits=in_bits, out_bits=out_bits)
    _, peak_owned = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    output_bytes = result.nbytes
    required = input_bytes + output_bytes
    auxiliary = max(0, peak_owned - required)
    overhead_ratio = auxiliary / required

    print(f"image            : {height}x{width} ({pixels} pixels, 10-bit)")
    print(f"python per-pixel : {py_time*1000:9.2f} ms")
    print(f"C++ kernel       : {cpp_time*1000:9.3f} ms")
    print(f"speedup          : {speedup:9.1f}x  (target >= 6x)")
    print(f"input+output     : {required/1e6:9.2f} MB")
    print(f"aux peak (preout): {peak/1e3:9.2f} KB")
    print(f"aux overhead     : {overhead_ratio*100:9.2f}%  (target < 20%)")

    assert speedup >= 6.0, "speedup target missed"
    assert overhead_ratio < 0.20, "memory overhead target missed"
    print("OK: both performance targets met")


if __name__ == "__main__":
    main()
