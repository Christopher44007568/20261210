import copy
import unittest

import torch
from torch import nn

from multitask_trainer.accumulation import GradientAccumulator
from multitask_trainer.config import AccumulationMode, FairnessMode, TrainerConfig
from multitask_trainer.data import TaskData, make_synthetic_tasks
from multitask_trainer.model import MultiTaskModel
from multitask_trainer.reference import merged_reference_gradients
from multitask_trainer.sharding import ShardPlan
from multitask_trainer.trainer import ParallelMultiTaskTrainer, SerialMultiTaskTrainer


def max_relative_error(actual, expected, epsilon=1e-12):
    denominator = expected.detach().abs().clamp_min(epsilon)
    return float(((actual.detach() - expected.detach()).abs() / denominator).max().item())


class OrderAndAccumulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.tasks = make_synthetic_tasks(
            sizes=(21, 13, 9, 5),
            input_dim=6,
            dtype=torch.float64,
            missing_rate=0.15,
            seed=19,
        )
        cls.names = [task.name for task in cls.tasks]

    def test_task_permutation_does_not_change_parallel_update(self):
        base = MultiTaskModel(self.names, 6, hidden_sizes=(12, 12)).double()
        first_model = copy.deepcopy(base)
        reversed_model = copy.deepcopy(base)
        first = ParallelMultiTaskTrainer(
            first_model,
            config=TrainerConfig(lr=0.01, dtype="float64", fairness=FairnessMode.EQUAL),
            workers=2,
        )
        reversed_trainer = ParallelMultiTaskTrainer(
            reversed_model,
            config=TrainerConfig(lr=0.01, dtype="float64", fairness=FairnessMode.EQUAL),
            workers=2,
        )
        first_report = first.train_step(self.tasks)
        reversed_report = reversed_trainer.train_step(list(reversed(self.tasks)))
        first.close()
        reversed_trainer.close()

        for left, right in zip(first_model.parameters(), reversed_model.parameters()):
            self.assertLess(max_relative_error(left, right), 1e-12)
        for name in self.names:
            self.assertAlmostEqual(
                first_report.tasks[name].loss,
                reversed_report.tasks[name].loss,
                places=12,
            )

    def test_round_robin_execution_matches_canonical_reduction(self):
        base = MultiTaskModel(self.names, 6, hidden_sizes=(12, 12)).double()
        canonical_model = copy.deepcopy(base)
        round_robin_model = copy.deepcopy(base)
        canonical = ParallelMultiTaskTrainer(
            canonical_model,
            config=TrainerConfig(lr=0.01, dtype="float64"),
            workers=3,
        )
        round_robin = ParallelMultiTaskTrainer(
            round_robin_model,
            config=TrainerConfig(lr=0.01, dtype="float64"),
            workers=3,
        )
        plan = ShardPlan.from_tasks(
            self.tasks,
            shard_counts={name: 2 for name in self.names},
            mode="uneven",
        )
        canonical.train_step(self.tasks, plan=plan, order_policy="canonical")
        round_robin.train_step(self.tasks, plan=plan, order_policy="round_robin")
        canonical.close()
        round_robin.close()
        for left, right in zip(canonical_model.parameters(), round_robin_model.parameters()):
            self.assertLess(max_relative_error(left, right), 1e-8)

    def test_gradient_accumulator_boundary_and_tail_flush(self):
        model = nn.Linear(1, 1, bias=False)
        with torch.no_grad():
            model.weight.copy_(torch.tensor([[2.0]]))
        optimizer = torch.optim.SGD(model.parameters(), lr=0.1)
        accumulator = GradientAccumulator(model, optimizer, accumulation_steps=2)

        first_loss = (model(torch.tensor([[1.0]])) - torch.zeros(1, 1)) ** 2
        second_loss = (model(torch.tensor([[2.0]])) - torch.zeros(1, 1)) ** 2
        self.assertFalse(accumulator.accumulate(first_loss))
        self.assertEqual(accumulator.pending_microbatches, 1)
        self.assertTrue(accumulator.accumulate(second_loss))
        self.assertEqual(accumulator.completed_updates, 1)
        self.assertAlmostEqual(model.weight.item(), 1.0, places=12)

        third_loss = (model(torch.tensor([[1.0]])) - torch.zeros(1, 1)) ** 2
        accumulator.accumulate(third_loss)
        self.assertEqual(accumulator.completed_updates, 1)
        self.assertEqual(accumulator.flush(), 2)
        self.assertEqual(accumulator.completed_updates, 2)

    def test_uneven_shard_sample_weighting_matches_full_task(self):
        task = TaskData(
            "solo",
            torch.tensor([[0.0], [1.0], [2.0], [3.0], [4.0], [5.0]], dtype=torch.float64),
            torch.tensor([0.0, 1.0, 0.0, 1.0, 0.0, 1.0], dtype=torch.float64),
            loss_kind="mse",
        )
        model = MultiTaskModel(["solo"], input_dim=1, hidden_sizes=(4,)).double()
        config = TrainerConfig(
            lr=0.01,
            dtype="float64",
            accumulation_mode=AccumulationMode.SAMPLE_WEIGHTED,
        )
        trainer = SerialMultiTaskTrainer(model, config=config, torch_threads=1)
        plan = ShardPlan.from_tasks(
            [task],
            shard_sizes={"solo": [1, 5]},
        )
        initial_model = copy.deepcopy(model)
        expected_gradients = merged_reference_gradients(initial_model, [task])
        report = trainer.train_step([task], plan=plan)
        for parameter, expected in zip(model.parameters(), expected_gradients):
            self.assertIsNotNone(parameter.grad)
            self.assertLess(max_relative_error(parameter.grad, expected), 1e-12)
        self.assertEqual([job.scale for job in report.jobs], [1.0 / 6.0, 5.0 / 6.0])

        equal_config = TrainerConfig(
            lr=0.01,
            dtype="float64",
            accumulation_mode=AccumulationMode.MICROBATCH_EQUAL,
        )
        equal_model = copy.deepcopy(model)
        equal_trainer = SerialMultiTaskTrainer(equal_model, config=equal_config, torch_threads=1)
        equal_report = equal_trainer.train_step([task], plan=plan)
        self.assertEqual([job.scale for job in equal_report.jobs], [0.5, 0.5])


if __name__ == "__main__":
    unittest.main()
