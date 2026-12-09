"""Single-process reference pipeline and bounded multi-worker pool.

Workers pull tasks from a bounded input queue and push results into a bounded
output queue, so out-of-order buffering is explicitly capped.  The parent
process reorders results by the original sample index before delivery; the
augmentation itself is index-seeded (see :mod:`augment.rng`), so worker
scheduling can never alter any sample's output.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import queue as queue_mod
from contextlib import contextmanager
from typing import Dict, Iterable, List, Optional

from .dataset import Sample
from .memory import MemoryAccountant
from .transforms import AugmentConfig, AugmentPipeline


def _result_payload(index: int, image, boxes, mask) -> Dict:
    return {
        "index": index,
        "image": image,
        "boxes": boxes,
        "mask": mask,
        "valid_count": int(mask.sum()),
    }


def run_reference(dataset: Iterable[Sample], config: AugmentConfig,
                  base_seed: int):
    """Run every sample through one pipeline in index order.

    Returns ``(results, accountant)`` where ``accountant.peak_bytes`` is the
    peak temporary memory used by augmentation scratch buffers.
    """
    accountant = MemoryAccountant()
    pipeline = AugmentPipeline(config, accountant)
    results = []
    for sample in dataset:
        image, boxes, mask = pipeline.process(
            sample.image, sample.boxes, sample.mask,
            sample.index, base_seed)
        results.append(_result_payload(sample.index, image, boxes, mask))
    return results, accountant


def _worker_loop(config: AugmentConfig, base_seed: int,
                 task_queue: mp.Queue, result_queue: mp.Queue) -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    pipeline = AugmentPipeline(config)
    while True:
        task = task_queue.get()
        if task is None:
            result_queue.put(None)
            return
        position, index, image, boxes, mask = task
        try:
            out_image, out_boxes, out_mask = pipeline.process(
                image, boxes, mask, index, base_seed)
            payload = _result_payload(
                index, out_image, out_boxes, out_mask)
            payload["position"] = position
            result_queue.put(payload)
        except Exception as exc:  # noqa: BLE001 - surface to parent
            result_queue.put(("error", position, repr(exc)))


class MultiWorkerPipeline:
    """Process pool with bounded queues and ordered result delivery."""

    def __init__(self, config: AugmentConfig, base_seed: int,
                 num_workers: int, max_in_flight: Optional[int] = None,
                 start_method: str = "fork") -> None:
        if num_workers < 1:
            raise ValueError("num_workers must be >= 1")
        self.config = config
        self.base_seed = base_seed
        self.num_workers = int(num_workers)
        self.max_in_flight = int(
            max_in_flight if max_in_flight is not None
            else 2 * self.num_workers)
        self._ctx = mp.get_context(start_method)
        self._task_queue: Optional[mp.Queue] = None
        self._result_queue: Optional[mp.Queue] = None
        self._workers: List[mp.Process] = []

    def start(self) -> "MultiWorkerPipeline":
        capacity = max(self.num_workers, self.max_in_flight)
        self._task_queue = self._ctx.Queue(maxsize=capacity)
        self._result_queue = self._ctx.Queue(maxsize=capacity)
        for _ in range(self.num_workers):
            process = self._ctx.Process(
                target=_worker_loop,
                args=(self.config, self.base_seed,
                      self._task_queue, self._result_queue))
            process.daemon = True
            process.start()
            self._workers.append(process)
        return self

    def close(self) -> None:
        if self._task_queue is not None:
            for _ in self._workers:
                self._task_queue.put(None)
        for process in self._workers:
            process.join(timeout=10)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        for queue in (self._task_queue, self._result_queue):
            if queue is not None:
                queue.close()
        self._workers.clear()
        self._task_queue = None
        self._result_queue = None

    def __enter__(self) -> "MultiWorkerPipeline":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def run(self, dataset: Iterable[Sample]) -> List[Dict]:
        if self._task_queue is None or self._result_queue is None:
            raise RuntimeError("pipeline must be started before run()")
        samples = list(dataset)
        tasks = [
            (position, sample.index, sample.image, sample.boxes,
             sample.mask)
            for position, sample in enumerate(samples)]
        received: Dict[int, Dict] = {}
        next_task = 0
        try:
            while len(received) < len(tasks):
                while next_task < len(tasks):
                    try:
                        self._task_queue.put(tasks[next_task], block=False)
                        next_task += 1
                    except queue_mod.Full:
                        break
                message = self._result_queue.get()
                if isinstance(message, tuple) and message[0] == "error":
                    raise RuntimeError(
                        f"worker failed on task position {message[1]}: "
                        f"{message[2]}")
                received[message["position"]] = message
        except BaseException:
            while next_task < len(tasks):
                try:
                    while True:
                        self._result_queue.get(block=False)
                except queue_mod.Empty:
                    pass
                try:
                    self._task_queue.put(tasks[next_task], block=False)
                    next_task += 1
                except queue_mod.Full:
                    break
            raise

        ordered: List[Optional[Dict]] = [None] * len(samples)
        for position, payload in received.items():
            ordered[position] = payload
        if any(payload is None for payload in ordered):
            raise RuntimeError("internal error: missing worker result")
        return ordered


@contextmanager
def multi_worker_pipeline(config: AugmentConfig, base_seed: int,
                          num_workers: int,
                          max_in_flight: Optional[int] = None):
    pool = MultiWorkerPipeline(
        config, base_seed, num_workers, max_in_flight)
    pool.start()
    try:
        yield pool
    finally:
        pool.close()
