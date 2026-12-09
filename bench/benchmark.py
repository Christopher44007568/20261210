"""Throughput and memory benchmark: worker pool vs single-process reference.

The pool is started once and timed over repeated full-dataset runs, so process
spawn cost is reported separately and never hides steady-state throughput.
"""

import os
import time

import numpy as np

from augment.dataset import SyntheticDetectionDataset
from augment.memory import nbytes
from augment.pipeline import MultiWorkerPipeline, run_reference
from augment.transforms import AugmentConfig


NUM_SAMPLES = 48
BASE_SEED = 20261210
REPEATS = 3


def time_runs(fn, repeats):
    durations = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        durations.append(time.perf_counter() - start)
    return min(durations)


def main():
    dataset = SyntheticDetectionDataset(NUM_SAMPLES)
    config = AugmentConfig(
        target_h=dataset.target_h, target_w=dataset.target_w)
    num_workers = min(4, os.cpu_count() or 1)

    def reference_run():
        results, accountant = run_reference(dataset, config, BASE_SEED)
        return results, accountant

    ref_time = time_runs(reference_run, REPEATS)
    _, accountant = reference_run()

    pool = MultiWorkerPipeline(
        config, BASE_SEED, num_workers, max_in_flight=2 * num_workers)
    startup_start = time.perf_counter()
    pool.start()
    startup = time.perf_counter() - startup_start
    worker_time = time_runs(lambda: pool.run(dataset), REPEATS)
    worker_results = pool.run(dataset)
    pool.close()

    ref_results, _ = reference_run()
    for expected, actual in zip(ref_results, worker_results):
        np.testing.assert_array_equal(actual["image"], expected["image"])
        np.testing.assert_allclose(
            actual["boxes"], expected["boxes"], atol=1e-5)
        np.testing.assert_array_equal(actual["mask"], expected["mask"])

    speedup = ref_time / worker_time
    budget = 1.5 * dataset.largest_sample_bytes
    image_bytes = sum(nbytes(sample.image) for sample in dataset)

    print("=" * 64)
    print(f"samples                : {NUM_SAMPLES}")
    print(f"workers                : {num_workers}")
    print(f"max in-flight (bounded): {2 * num_workers}")
    print(f"reference time (best)  : {ref_time:.4f} s "
          f"({NUM_SAMPLES / ref_time:.1f} samples/s)")
    print(f"worker time (best)     : {worker_time:.4f} s "
          f"({NUM_SAMPLES / worker_time:.1f} samples/s)")
    print(f"pool startup (once)    : {startup:.4f} s")
    print(f"speedup                : {speedup:.2f}x")
    print(f"peak scratch bytes     : {accountant.peak_bytes}")
    print(f"largest sample bytes   : {dataset.largest_sample_bytes}")
    print(f"1.5x budget            : {int(budget)}")
    print(f"scratch / budget       : "
          f"{accountant.peak_bytes / budget:.3f}")
    print(f"total input image bytes: {image_bytes}")
    print("parity check           : OK (images, boxes<=1e-5, masks)")
    print("=" * 64)

    if speedup < 2.0:
        raise SystemExit(
            f"throughput regression: speedup {speedup:.2f}x < 2.0x")
    if accountant.peak_bytes > budget:
        raise SystemExit("scratch memory exceeds 1.5x largest sample")


if __name__ == "__main__":
    main()
