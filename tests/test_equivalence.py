import copy
import unittest
from types import SimpleNamespace

import torch

from multitask_trainer.config import FairnessMode, TrainerConfig
from multitask_trainer.data import TaskData, make_synthetic_tasks
from multitask_trainer.model import MultiTaskModel
from multitask_trainer.reference import (
    independent_task_gradients,
    merged_reference_gradients,
)
from multitask_trainer.trainer import ParallelMultiTaskTrainer, SerialMultiTaskTrainer


def max_relative_error(actual: torch.Tensor, expected: torch.Tensor, epsilon: float = 1e-12) -> float:
    denominator = expected.detach().abs().clamp_min(epsilon)
    return float(((actual.detach() - expected.detach()).abs() / denominator).max().item())


def parameter_error(first: torch.nn.Module, second: torch.nn.Module) -> float:
    return max(
        max_relative_error(left, right)
        for left, right in zip(first.parameters(), second.parameters())
    )


class EquivalenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        torch.manual_seed(42)
        cls.tasks = make_synthetic_tasks(
            sizes=(37, 19, 11),
            input_dim=8,
            dtype=torch.float64,
            missing_rate=0.2,
            seed=7,
        )
        cls.names = [task.name for task in cls.tasks]
        cls.base_model = MultiTaskModel(
            cls.names,
            input_dim=8,
            hidden_sizes=(16, 16),
            output_dim=1,
        ).double()
        cls.config = TrainerConfig(lr=0.01, dtype="float64", fairness=FairnessMode.EQUAL)

    def test_serial_parallel_and_filtered_reference_match(self):
        expected_gradients = merged_reference_gradients(self.base_model, self.tasks)
        expected_parameters = [
            parameter.detach() - self.config.lr * gradient
            for parameter, gradient in zip(self.base_model.parameters(), expected_gradients)
        ]

        serial_model = copy.deepcopy(self.base_model)
        parallel_model = copy.deepcopy(self.base_model)
        serial_trainer = SerialMultiTaskTrainer(
            serial_model, config=self.config, torch_threads=1
        )
        parallel_trainer = ParallelMultiTaskTrainer(
            parallel_model, config=self.config, workers=3, torch_threads=1
        )
        serial_report = serial_trainer.train_step(self.tasks)
        parallel_report = parallel_trainer.train_step(self.tasks)
        parallel_trainer.close()

        self.assertLess(parameter_error(serial_model, parallel_model), 1e-8)
        for actual, expected in zip(serial_model.parameters(), expected_parameters):
            self.assertLess(max_relative_error(actual, expected), 1e-12)
        for parameter, expected_gradient in zip(serial_model.parameters(), expected_gradients):
            self.assertIsNotNone(parameter.grad)
            self.assertLess(max_relative_error(parameter.grad, expected_gradient), 1e-12)
        for name in self.names:
            self.assertAlmostEqual(
                serial_report.tasks[name].loss,
                parallel_report.tasks[name].loss,
                places=12,
            )
            self.assertTrue(serial_report.tasks[name].active)

    def test_each_task_gradient_matches_valid_rows_only(self):
        gradients_by_task = independent_task_gradients(self.base_model, self.tasks)
        parameters = list(self.base_model.parameters())
        for task in self.tasks:
            valid_index = task.valid_indices()
            features = task.features[valid_index]
            labels = task.labels[valid_index]
            prediction = self.base_model.forward_task(task.name, features)
            reference_loss = ((prediction - labels.to(prediction.dtype)) ** 2).mean()
            reference_gradients = torch.autograd.grad(
                reference_loss, parameters, allow_unused=True
            )
            actual_gradients = gradients_by_task[task.name]
            for actual, reference in zip(actual_gradients, reference_gradients):
                expected = torch.zeros_like(actual) if reference is None else reference
                self.assertLess(max_relative_error(actual, expected), 1e-12)

    def test_outputs_on_valid_rows_match_masked_reference(self):
        for task in self.tasks:
            valid_index = task.valid_indices()
            with torch.no_grad():
                full_output = self.base_model.forward_task(task.name, task.features)
                valid_output = self.base_model.forward_task(
                    task.name, task.features[valid_index]
                )
            self.assertTrue(
                torch.allclose(
                    full_output[valid_index],
                    valid_output,
                    atol=1e-12,
                    rtol=1e-12,
                )
            )

    def test_fully_missing_task_is_equivalent_to_removing_it(self):
        missing_task = TaskData(
            name="task_missing",
            features=torch.randn(5, 8, dtype=torch.float64),
            labels=None,
        )
        names_with_missing = self.names + [missing_task.name]
        model_with_missing = MultiTaskModel(
            names_with_missing, input_dim=8, hidden_sizes=(16, 16)
        ).double()
        model_without_missing = copy.deepcopy(self.base_model)
        model_with_missing.load_state_dict(self.base_model.state_dict(), strict=False)

        trainer_with = SerialMultiTaskTrainer(
            model_with_missing, config=self.config, torch_threads=1
        )
        trainer_without = SerialMultiTaskTrainer(
            model_without_missing, config=self.config, torch_threads=1
        )
        report_with = trainer_with.train_step(self.tasks + [missing_task])
        report_without = trainer_without.train_step(self.tasks)

        self.assertFalse(report_with.tasks["task_missing"].active)
        self.assertEqual(report_with.tasks["task_missing"].valid_count, 0)
        self.assertLess(parameter_error(model_with_missing, model_without_missing), 1e-12)
        for name in self.names:
            self.assertAlmostEqual(
                report_with.tasks[name].loss,
                report_without.tasks[name].loss,
                places=12,
            )


if __name__ == "__main__":
    unittest.main()
