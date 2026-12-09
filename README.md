# Multi-Task Shard Trainer

一个从零实现的 PyTorch CPU 多任务训练器，覆盖缺失任务标签、梯度累积、
不均衡任务分片、确定性顺序归并、公平调度和可复核的吞吐/内存门槛。

## 需求映射

| 题面要求 | 实现位置 | 验证方式 |
| --- | --- | --- |
| 缺失任务标签 | `multitask_trainer/data.py`、`losses.py` | `tests/test_data_sharding.py`、`tests/test_losses.py`、`tests/test_equivalence.py` |
| 梯度累积 | `accumulation.py`、`trainer.py` 的窗口缩放 | `tests/test_order_accumulation.py` |
| 不均衡任务分片 | `sharding.py` 的 balanced/uneven/explicit 分片与 round-robin 队列 | `tests/test_data_sharding.py`、`tests/test_order_accumulation.py` |
| 与去掉缺失项的单机参考一致 | `reference.py`、`engine.py` 的规范串行归并 | `tests/test_equivalence.py`，float64 下误差约机器精度 |
| 任务顺序不改变更新方向 | `ShardPlan` 按任务名规范化，归并权重与顺序解耦 | `test_task_permutation_does_not_change_parallel_update` |
| 吞吐 ≥ 逐任务串行 1.6 倍 | `benchmark.py`、`benchmarks/throughput.py` | 最终实测中位数约 2.43x，门槛脚本退出码 0 |
| 跨任务临时状态 ≤ 参数 20% | `memory.py`、`engine.py` 的单次归并 | 基准实测元素比 0.0031、字节比 0.0062 |
| 不丢弃有效任务、防止高损失长期压制 | `trainer.py`、`fairness.py`、`sharding.py` | 全任务活跃断言、有界 EMA 系数测试 |
| 单任务梯度错误会导致失败 | 每个任务独立梯度 oracle 与逐参数比较 | `test_each_task_gradient_matches_valid_rows_only` |

## 运行

标准环境先安装依赖：

```bash
python3 -m pip install -r requirements.txt
python3 run_all_tests.py
python3 benchmarks/throughput.py
```

本容器已把 CPU 版 PyTorch 2.15 装在 `/home/hj/.local/lib/python3.12/site-packages`。
`run_all_tests.py` 和 `benchmarks/throughput.py` 会自动加入该路径；也可以显式设置：

```bash
export PYTHONPATH=/home/hj/.local/lib/python3.12/site-packages
python3 -m pytest -q
python3 -m multitask_trainer --check
```

`python3 -m multitask_trainer --check` 运行小型 float64 串行/并行等价、
顺序和内存检查；`python3 -m multitask_trainer --benchmark` 运行完整吞吐门。

## 基本接口

```python
import torch

from multitask_trainer import (
    FairnessMode,
    MultiTaskModel,
    ParallelMultiTaskTrainer,
    TaskData,
    TrainerConfig,
)

tasks = [
    TaskData.from_rows(
        "vision",
        features=[[0.1, 0.2], [0.3, 0.4], [0.5, 0.6]],
        labels=[1.0, None, 2.0],
        loss_kind="mse",
    ),
    TaskData.from_rows(
        "text",
        features=[[0.2, 0.1], [0.4, 0.3]],
        labels=[0.2, 0.7],
        loss_kind="mse",
    ),
]

model = MultiTaskModel(
    task_names=[task.name for task in tasks],
    input_dim=2,
    hidden_sizes=(32, 32),
    output_dim=1,
).double()

config = TrainerConfig(
    lr=1e-3,
    dtype="float64",
    workers=4,
    torch_threads=1,
    fairness=FairnessMode.EQUAL,
)
trainer = ParallelMultiTaskTrainer(model, config=config)
report = trainer.train_step(tasks)
trainer.close()

print(report.total_loss)
for name, task_report in report.tasks.items():
    print(name, task_report.loss, task_report.valid_count, task_report.active)
```

需要严格复现最朴素的等权多任务目标时，使用 `TrainerConfig(fairness=FairnessMode.EQUAL)`。
默认的 `BOUNDED_EMA` 会根据历史损失 EMA 把任务系数限制在基准权重的
`[0.5, 2.0]` 区间；第一步没有历史时仍为等权。任何任务系数都为正，
因此高损失任务只会被有界降权，不会被删除。

## 语义保证

- 样本级缺失支持 `None`、浮点 `NaN`、显式布尔 `mask`，分类任务还支持
  `ignore_index`。缺失行不进入损失和梯度分母；全缺失任务返回零损失和零梯度，
  不会产生 NaN。
- 整个任务的标签为 `None` 时，该任务在当前窗口标记为 inactive，但仍在模型、
  计划和报告中保留；对更新的数学效果与直接从任务列表删除该项一致。
- 不均衡分片可以用 `ShardPlan.from_tasks(..., shard_counts=...)`、
  `shard_sizes=...` 或 `mode="uneven"` 构造；显式分片大小之和必须等于样本数。
- 样本加权累积按 `shard_valid_count / task_window_valid_count` 缩放分片均值，
  因此长短分片和缺失分布不会让大分片获得不合理的额外权重。
- `GradientAccumulator` 提供标准的每 K 个微批更新和尾部 `flush()`；
  `train_epoch(..., accumulation_steps=K)` 则按分片作业窗口执行同样的累积边界。
- 规范串行路径按排序后的任务名和分片 ID 做确定性 `autograd.grad` 归并；
  线程并行路径只把独立任务/分片的梯度合并进同一个规范梯度缓冲。
  并行归并使用锁保护累加器，报告中只保存损失、计数和范数等 Python 标量。
- 任务输入顺序只影响调度列表；计划内部按任务名规范化。随机种子固定的
  round-robin/random 调度也只改变执行顺序，不改变线性求和的目标。

## 吞吐与内存口径

默认基准构造 8 个任务，样本数为
`(1024, 512, 256, 128, 64, 32, 16, 8)`，每个任务再切成 2 个非均匀分片，
共 16 个分片作业；模型为 `256 -> 512 -> 512 -> 512 -> 1`，共 661,000 个参数。
数据含 5% 样本级缺失，有效样本数为 1,930。

基准比较的是同一份工作、同一模型和同一优化器步：

- 串行侧：`SerialMultiTaskTrainer`，单 worker 规范循环，每个 PyTorch 算子 1 线程。
- 并行侧：`ParallelMultiTaskTrainer(workers=4, torch_threads=1)`，
  4 个分片 worker 并发计算，每个算子 1 线程，最后只做一次梯度归并。
- 计时包含完整前向、反向、归并和 `optimizer.step()`；先 warmup，
  再取 15 次中位数。

最近一次 `python3 benchmarks/throughput.py --repeats 15 --warmup 5`
（产物保存在 `artifacts/validation/benchmark.txt`）结果为：

- 串行中位数：78.832 ms，约 24,483 samples/s。
- 并行中位数：32.453 ms，约 59,471 samples/s。
- 中位加速比：2.429x；最小单次时间比：2.366x；门限 1.60x，`RESULT: PASS`。
- 跨任务协调状态：分片索引元素 2,040，相对 661,000 参数为 0.0031；
  索引存储字节相对参数字节为 0.0062，均远低于 20%。

这里的内存比例只统计协调层长期持有的分片索引和调度状态；每个参数必需的
`.grad` 缓冲是标准训练状态，不是按任务复制的跨任务临时状态。实现不保存
T 份任务梯度张量，因此不会随任务数线性增长梯度副本。

在本机 16 核 CPU 上，`workers=4` 是稳定甜点；继续增加到 8/16 个并发
`autograd` 作业会出现线程和 autograd 引擎争用，默认配置不使用这些拓扑。
可用 `python3 benchmarks/throughput.py --workers N --baseline-threads M`
测量其他线程预算。

## 验证结果

- `python3 run_all_tests.py`：21 个 `unittest` 全部通过，约 3.36 秒；
  日志见 `artifacts/validation/unittest.log`。
- `python3 -m pytest -q`：21 项通过。
- 随机种子压力：8 组种子、每组 3 个串行/并行步，参数最大相对误差均不超过
  `2e-16`，任务损失相对误差为 0。
- `python3 -m multitask_trainer --check`：小型 float64 用例中
  串行/并行参数、梯度和损失最大相对误差为 0，内存比例 0.0447，`RESULT: PASS`。

## 目录

- `multitask_trainer/config.py`：训练、执行、累积和公平策略配置。
- `multitask_trainer/data.py`：任务/批次数据结构、缺失标签转换和合成负载。
- `multitask_trainer/sharding.py`：不均衡分片、计划和公平执行顺序。
- `multitask_trainer/model.py`：共享主干与按名注册的任务头。
- `multitask_trainer/losses.py`：掩码 MSE/交叉熵。
- `multitask_trainer/accumulation.py`：标准梯度累积器。
- `multitask_trainer/fairness.py`：损失 EMA 与有界任务系数。
- `multitask_trainer/engine.py`：确定性串行归并和线程分片执行器。
- `multitask_trainer/trainer.py`：高层训练器、串行/并行子类和报告。
- `multitask_trainer/reference.py`：独立单任务梯度和单机参考归并。
- `multitask_trainer/memory.py`：实际张量存储记账与 20% 门。
- `multitask_trainer/benchmark.py`、`benchmarks/throughput.py`：吞吐基准。
- `tests/`：正确性、边界、顺序、累积、公平、内存和 CLI 测试。
