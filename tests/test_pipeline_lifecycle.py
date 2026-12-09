import unittest

from augment.dataset import SyntheticDetectionDataset
from augment.transforms import AugmentConfig
from augment.pipeline import MultiWorkerPipeline


class PipelineLifecycleTests(unittest.TestCase):
    def test_run_before_start_raises(self):
        dataset = SyntheticDetectionDataset(4)
        config = AugmentConfig(
            target_h=dataset.target_h, target_w=dataset.target_w)
        pool = MultiWorkerPipeline(config, 1, 2)
        with self.assertRaises(RuntimeError):
            pool.run(dataset)

    def test_context_manager_reaps_workers(self):
        dataset = SyntheticDetectionDataset(8)
        config = AugmentConfig(
            target_h=dataset.target_h, target_w=dataset.target_w)
        with MultiWorkerPipeline(config, 1, 3) as pool:
            results = pool.run(dataset)
        self.assertEqual(len(results), 8)
        self.assertEqual(pool._workers, [])
        self.assertIsNone(pool._task_queue)

    def test_invalid_worker_count(self):
        with self.assertRaises(ValueError):
            MultiWorkerPipeline(
                AugmentConfig(target_h=8, target_w=8), 1, 0)

    def test_worker_failure_surfaces_to_parent(self):
        dataset = SyntheticDetectionDataset(1)
        config = AugmentConfig(
            target_h=dataset.target_h, target_w=dataset.target_w)

        class BrokenPipeline(MultiWorkerPipeline):
            def start(self):
                import multiprocessing as mp
                ctx = mp.get_context("fork")
                self._task_queue = ctx.Queue(maxsize=4)
                self._result_queue = ctx.Queue(maxsize=4)

                def broken_loop(task_queue, result_queue):
                    task_queue.get()
                    result_queue.put(("error", 0, "boom"))

                process = ctx.Process(
                    target=broken_loop,
                    args=(self._task_queue, self._result_queue))
                process.daemon = True
                process.start()
                self._workers.append(process)
                return self

        with BrokenPipeline(config, 1, 1) as pool:
            with self.assertRaises(RuntimeError):
                pool.run(dataset)


if __name__ == "__main__":
    unittest.main()
