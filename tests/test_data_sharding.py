import unittest

import torch

from multitask_trainer.data import TaskData
from multitask_trainer.sharding import ShardPlan, partition_sizes


class DataAndShardingTests(unittest.TestCase):
    def test_from_rows_marks_none_and_nan_labels_missing(self):
        task = TaskData.from_rows(
            "missing_demo",
            [[0.0], [1.0], [2.0], [3.0]],
            [0.1, None, float("nan"), 0.3],
            loss_kind="mse",
        )
        self.assertEqual(task.valid_mask().tolist(), [True, False, False, True])
        self.assertEqual(task.valid_indices().tolist(), [0, 3])
        batch = task.batch(torch.tensor([0, 1, 2, 3]))
        self.assertEqual(batch.valid_count, 2)
        self.assertEqual(batch.labels.dtype, torch.float64)

    def test_classification_none_label_becomes_ignored_mask(self):
        task = TaskData.from_rows(
            "class_demo",
            [[0.0, 1.0], [1.0, 0.0], [0.0, 0.0]],
            [0, None, 2],
            loss_kind="ce",
        )
        self.assertEqual(task.labels.dtype, torch.long)
        self.assertEqual(task.valid_mask().tolist(), [True, False, True])

    def test_partition_sizes_support_balanced_uneven_and_explicit(self):
        self.assertEqual(partition_sizes(10, 4, mode="balanced"), [3, 3, 2, 2])
        uneven = partition_sizes(10, 4, mode="uneven", imbalance_ratio=4.0)
        self.assertEqual(sum(uneven), 10)
        self.assertTrue(all(size > 0 for size in uneven))
        self.assertGreaterEqual(max(uneven), min(uneven))
        self.assertEqual(
            partition_sizes(7, sizes=[1, 2, 4]),
            [1, 2, 4],
        )
        with self.assertRaises(ValueError):
            partition_sizes(7, sizes=[1, 2])

    def test_round_robin_order_interleaves_imbalanced_tasks(self):
        tasks = [
            TaskData("small", torch.randn(1, 2)),
            TaskData("large", torch.randn(10, 2)),
            TaskData("medium", torch.randn(3, 2)),
        ]
        plan = ShardPlan.from_tasks(
            tasks,
            shard_counts={"large": 3, "medium": 1, "small": 1},
        )
        self.assertEqual(plan.task_names, ("large", "medium", "small"))
        order = plan.indices_for_policy("round_robin")
        self.assertEqual(sorted(order), list(range(len(plan.shards))))
        self.assertEqual(order[:3], [0, 3, 4])
        self.assertEqual(len(order), 5)

    def test_plan_canonicalizes_task_order(self):
        tasks = [
            TaskData("zeta", torch.randn(2, 2)),
            TaskData("alpha", torch.randn(2, 2)),
        ]
        plan = ShardPlan.from_tasks(tasks)
        self.assertEqual([shard.task_name for shard in plan.shards], ["alpha", "zeta"])
        self.assertEqual(plan.indices_for_policy("canonical"), [0, 1])


if __name__ == "__main__":
    unittest.main()
