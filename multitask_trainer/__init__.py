from .accumulation import GradientAccumulator
from .benchmark import BenchmarkConfig, BenchmarkReport, run_benchmark
from .config import AccumulationMode, ExecutionMode, FairnessMode, TrainerConfig
from .data import TaskBatch, TaskData, make_synthetic_tasks
from .engine import JobReport, WindowResult
from .fairness import FairnessTracker, TaskFairnessState
from .losses import compute_task_loss, masked_cross_entropy, masked_mse
from .memory import MemoryReport, measure_memory
from .model import Backbone, MultiTaskModel, TaskHead
from .reference import (
    independent_task_gradients,
    merged_reference_gradients,
    single_machine_reference_step,
)
from .sharding import ShardJob, ShardPlan, ShardSpec, partition_sizes
from .trainer import (
    ParallelMultiTaskTrainer,
    SerialMultiTaskTrainer,
    StepReport,
    TaskStepReport,
    MultiTaskTrainer,
)

__version__ = "1.0.0"

__all__ = [
    "GradientAccumulator",
    "BenchmarkConfig",
    "BenchmarkReport",
    "run_benchmark",
    "AccumulationMode",
    "ExecutionMode",
    "FairnessMode",
    "TrainerConfig",
    "TaskBatch",
    "TaskData",
    "make_synthetic_tasks",
    "JobReport",
    "WindowResult",
    "FairnessTracker",
    "TaskFairnessState",
    "compute_task_loss",
    "masked_cross_entropy",
    "masked_mse",
    "MemoryReport",
    "measure_memory",
    "Backbone",
    "MultiTaskModel",
    "TaskHead",
    "independent_task_gradients",
    "merged_reference_gradients",
    "single_machine_reference_step",
    "ShardJob",
    "ShardPlan",
    "ShardSpec",
    "partition_sizes",
    "ParallelMultiTaskTrainer",
    "SerialMultiTaskTrainer",
    "StepReport",
    "TaskStepReport",
    "MultiTaskTrainer",
    "__version__",
]
