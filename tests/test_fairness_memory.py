import unittest
from types import SimpleNamespace

import torch

from multitask_trainer.config import FairnessMode, TrainerConfig
from multitask_trainer.data import make_synthetic_tasks
from multitask_trainer.fairness import FairnessTracker
from multitask_trainer.memory import measure_memory
from multitask_trainer.model import MultiTaskModel
from multitask_trainer.trainer import ParallelMultiTaskTrainer, SerialMultiTaskTrainer


class FairnessAndMemoryTests(unittest.TestCase):
    def test_bounded_ema_reduces_high_loss_coefficient_without_dropping_task(self):
        config = TrainerConfig(
            fairness=FairnessMode.BOUNDED_EMA,
            fairness_ema=0.5,
            fairness_min_factor=0.5,
            fairness_max_factor=2.0,
        )
        tracker = FairnessTracker(["low", "high"], config)
        initial = tracker.coefficients({"low": 1.0, "high": 1.0})
        self.assertEqual(initial, {"low": 1.0, "high": 1.0})
        tracker.observe(
            {
                "low": SimpleNamespace(loss=0.1, gradient_norm=0.1),
                "high": SimpleNamespace(loss=100.0, gradient_norm=20.0),
            }
        )
        coefficients = tracker.coefficients({"low": 1.0, "high": 1.0})
        self.assertGreater(coefficients["low"], coefficients["high"])
        self.assertGreaterEqual(coefficients["high"], 0.5 - 1e-12)
        self.assertLessEqual(coefficients["low"], 2.0 + 1e-12)
        self.assertTrue(all(value > 0.0 for value in coefficients.values()))

    def test_high_loss_task_remains_scheduled_across_steps(self):
        torch.set_num_threads(1)
        tasks = make_synthetic_tasks(
            sizes=(24, 16, 8),
            input_dim=8,
            dtype=torch.float64,
            missing_rate=0.1,
            seed=5,
            high_loss_task=0,
            high_loss_scale=100.0,
        )
        names = [task.name for task in tasks]
        model = MultiTaskModel(names, 8, hidden_sizes=(12, 12)).double()
        config = TrainerConfig(
            lr=1e-4,
            dtype="float64",
            fairness=FairnessMode.BOUNDED_EMA,
        )
        trainer = SerialMultiTaskTrainer(model, config=config, torch_threads=1)
        coefficients_seen = []
        for _ in range(5):
            report = trainer.train_step(tasks)
            self.assertEqual(len(report.tasks), 3)
            self.assertTrue(all(task.active for task in report.tasks.values()))
            coefficients_seen.append(report.tasks["task_0"].coefficient)
        self.assertTrue(all(0.5 <= coefficient <= 2.0 for coefficient in coefficients_seen))
        self.assertLess(coefficients_seen[-1], coefficients_seen[0])

    def test_serial_and_parallel_bounded_fairness_stay_equivalent(self):
        torch.set_num_threads(1)
        tasks = make_synthetic_tasks(
            sizes=(18, 12, 6),
            input_dim=6,
            dtype=torch.float64,
            missing_rate=0.1,
            seed=8,
            high_loss_task=1,
        )
        names = [task.name for task in tasks]
        base = MultiTaskModel(names, 6, hidden_sizes=(10, 10)).double()
        serial_model = type(base)(names, 6, hidden_sizes=(10, 10)).double()
        serial_model.load_state_dict(base.state_dict())
        parallel_model = type(base)(names, 6, hidden_sizes=(10, 10)).double()
        parallel_model.load_state_dict(base.state_dict())
        config = TrainerConfig(lr=1e-3, dtype="float64", fairness=FairnessMode.BOUNDED_EMA)
        serial = SerialMultiTaskTrainer(serial_model, config=config, torch_threads=1)
        parallel = ParallelMultiTaskTrainer(parallel_model, config=config, workers=2)
        for _ in range(3):
            serial.train_step(tasks)
            parallel.train_step(tasks)
        parallel.close()
        errors = [
            torch.max(
                (left.detach() - right.detach()).abs()
                / right.detach().abs().clamp_min(1e-12)
            ).item()
            for left, right in zip(serial_model.parameters(), parallel_model.parameters())
        ]
        self.assertLess(max(errors), 1e-6)

    def test_coordination_memory_is_below_twenty_percent(self):
        tasks = make_synthetic_tasks(
            sizes=(1024, 512, 256, 128, 64, 32, 16, 8),
            input_dim=256,
            dtype=torch.float32,
            seed=3,
        )
        model = MultiTaskModel(
            [task.name for task in tasks],
            input_dim=256,
            hidden_sizes=(512, 512, 512),
        ).float()
        plan = __import__("multitask_trainer.sharding", fromlist=["ShardPlan"]).ShardPlan.from_tasks(
            tasks,
            shard_counts={task.name: 2 for task in tasks},
        )
        report = measure_memory(model, plan)
        self.assertLess(report.element_ratio, 0.20)
        self.assertLess(report.byte_ratio, 0.20)
        self.assertEqual(report.retained_task_gradient_copies, 0)
        self.assertTrue(report.passes)


if __name__ == "__main__":
    unittest.main()
