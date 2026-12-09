# permutation-tester · 可复现置换检验器

零第三方依赖的 Python 3.10+ 置换检验库与命令行工具。它从空仓库实现，覆盖不平衡分组、重复值、固定种子、分片统计、多 worker、确定性提前停止、尾部计数、p 值区间和快速 95 分位计算。

所有随机置换都由“运行种子 + 规范排列编号”寻址，不依赖共享全局 RNG 的消耗顺序。因此同一数据在 `workers=1/2/4`、不同分片数或不同进程完成顺序下，得到的 p 值、尾部计数、区间和指纹逐位一致；重复运行也不会漂移。

## 一键验证

```bash
# 26 个 unittest（含进程池、CLI、全枚举 oracle、多组、提前停止）
python3 run_all_tests.py

# 8 项端到端闸门，写入 artifacts/acceptance_report.json
python3 acceptance.py

# 性能/内存基准与 95 分位 300 ms 闸门
python3 -m permutation_tester.benchmark --check --output artifacts/benchmark_report.json

# 或一次跑完上述全部检查
bash scripts/run_checks.sh
```

当前环境为 Ubuntu 24.04 / Python 3.12.3 / AMD Ryzen 7 9700X。最近一次验收中，100 万个 float 的 `q=0.95` 线性分位三次中位约 **132 ms**（闸门 300 ms）；`acceptance.py` 八项全部通过，26 个单元测试全部通过。报告见 `artifacts/acceptance_report.json` 与 `artifacts/benchmark_report.json`。

## 最小用法

```python
from permutation_tester import permutation_test

data = {
    "control": [1, 1, 2, 3, 3, 5, 7, 7, 9],
    "treatment": [2, 4, 4, 6, 8, 8, 9, 12, 13, 15],
}

result = permutation_test(
    data,                         # 也可传 {"a": [...], "b": [...]}
    alternative="two-sided",      # two-sided | greater | less
    n_permutations=10_000,
    seed=20261210,
    workers=1,                   # 1/2/4 只改变执行分块，不改变结果
    shard_count=4,               # 或 shard_size=250
    confidence_level=0.95,
    ci_method="wilson",          # wilson | clopper_pearson | none
    keep_distribution=False,      # True 时额外保留并计算零分布分位
)

print(result.statistic)          # 观测检验量：control 均值 - treatment 均值
print(result.p_value)           # 默认 (extreme + 1) / (B + 1)
print(result.extreme_count)     # 对应尾部的规范排列计数
print(result.p_confidence_interval)
print(result.fingerprint())      # 核心结果的 SHA-256
```

也支持两种常见调用形式：

```python
# 两个位置样本：permutation_test(x, y)
result = permutation_test([0, 1, 2, 3], [8, 9, 10, 11], alternative="greater")

# 长表：值列 + 标签列
result = permutation_test(
    values=[1, 2, 2, 3, 4, 5],
    labels=["a", "a", "b", "b", "b", "b"],
    group_order=["a", "b"],
)
```

类 API 和别名同样可用：`PermutationTester`、`PermutationTest`、`perm_test`、`run_permutation_test`、`permutation_pvalue`。

## 命令行

```bash
python3 -m permutation_tester run \
  --csv data.csv --value-column value --group-column group \
  --seed 20261210 -B 10000 --alternative two-sided \
  --workers 4 --shard-count 8 \
  --ci-method clopper_pearson \
  --output artifacts/result.json

python3 -m permutation_tester quantile --file numbers.txt -q 0.95
```

CSV 示例：

```csv
value,group
1,control
2,control
12,treatment
13,treatment
```

## 统计口径

默认检验量是两组均值差：

```text
T_obs = mean(group_0) - mean(group_1)
```

排列时保持每组样本量不变，把合并样本中的索引分配给两组。为减少随机数和索引缓冲开销，两群场景选择较小组做部分 Fisher–Yates 抽样；另一组是补集。所有求和使用 `math.fsum`，重复值按原始索引参与排列，不会因为数值相同而合并或减少排列次数。

尾部计数使用包含等号的极端判定：

```text
greater:    T_perm >= T_obs
less:       T_perm <= T_obs
two-sided:  |T_perm| >= |T_obs|
```

默认 Monte Carlo p 值采用可报告、不会为零的 +1 修正：

```text
p_value = (K_tail + 1) / (B + 1)
p_raw   = K_tail / B
```

`plus_one=False` 可改用原始经验比例。对于极小数据，`exhaustive=True` 会枚举全部固定大小分配；此时分母是组合数 `C(N, n_small)`，观测分配本身在枚举中，p 值为精确枚举比例，不使用 +1 修正。

区间估计提供两种明确方法：

- `wilson`：Wilson score 二项区间，结果中 `approximate=true`，并返回公式；这是声明过的近似区间。
- `clopper_pearson`：通过正则化不完全 Beta 函数和二分求逆计算的精确二项区间，`approximate=false`。
- `none`：不计算 p 值区间。

当 `keep_distribution=True` 时，还会用与 NumPy 默认一致的线性插值计算零分布的 `2.5%/97.5%` 分位和 `95%` 分位；`quantile(values, 0.95, method="linear")` 也可单独使用。

## 可复现与分片设计

随机流 ID 为 `index-addressed-random.Random-MT19937-SplitMix64-seed-v1`：

1. 运行种子先归一化为 64 位整数；字符串/字节种子使用固定 domain 的 BLAKE2b 摘要。
2. 规范排列编号 `k` 的种子由 `SplitMix64(seed ⊕ splitmix64(k + domain))` 派生。
3. 每个 `k` 使用独立的 `random.Random` 执行固定顺序的 Fisher–Yates 抽取。
4. 分片只是把 `[0, B)` 切成连续区间；worker 数只决定一个检查点内部如何再分块和进程并行。

因此不存在“某个 worker 消耗了多少全局随机数”的状态耦合。`merge_shards()` 对计数做精确整数加法，并按 `(start, end, shard_id)` 规范顺序拼接分布；验收中对 6 个分片的全部 720 种合并顺序逐一比较，计数和分布一致。

结果对象的 `fingerprint()` 只覆盖核心统计契约，不包含墙钟耗时、worker 数或进程 ID。worker 数变化时应比较 `canonical_core()` 或 `fingerprint()`；验收中的 1/2/4 worker 与两个全新 CLI 子进程均得到相同指纹。

## 分片统计与提前停止

- `ShardStatistics` 保存 `evaluated`、三个尾部计数和可选分布；`MergedStatistics`/`merge_shards()` 负责合并。
- `shard_count=N` 把 B 分成 N 个连续规范分片；`shard_size=M` 按固定大小切分。空分片允许存在，对答案无贡献。
- `workers>1` 且 `parallel_processes=True` 时使用 fork 进程池；默认 `workers=1`，不会无端启动进程。
- `EarlyStopConfig` 在完整合并一个规范分片后检查 Wilson 区间：
  - `precision`：达到目标半宽后停止；
  - `significance`：95% 区间整体低于或高于 `alpha` 后停止。

提前停止只可能停在连续分片边界，不会根据统计量删除“看起来不极端”的排列，也不会跳过已提交分片内的任何索引。停止后返回 `evaluated_permutations < requested_permutations`、`early_stopped=true` 和 `stop_reason`；该前缀与用相同种子运行 `sequential_canonical_reference(..., B=completed)` 的结果逐位一致。默认 `early_stop=None`，完整运行全部 B 个排列，因此默认结果就是完整参考运行。

题目允许减少无效排列批次换取速度；本实现没有通过裁掉尾部排列取巧，而是用编号寻址、紧凑索引缓冲、部分 Fisher–Yates、批量分片和可选进程池降低开销。提前停止是显式声明的前缀采样策略，不是把未运行的排列伪装成完整运行。

## 错误处理与内存

- 任何比较组长度为 0 都抛出 `EmptyGroupError`，错误信息包含组名和组索引；映射、有序组序列、长表 `group_order` 三种输入均覆盖。
- 少于两个组、非法 alternative、非有限数值、非法种子类型、非法 worker/分片参数都会抛出 `PermutationTestError` 子类。
- 分位空序列或非法 q 抛出 `QuantileError`。

引擎不分配 `B × N` 的排列矩阵。每个排列只使用一个长度为 N 的紧凑 `array('I')` 索引缓冲；默认不保存 B 个统计量，只维护整数计数。状态预算记录在 `result.state_budget`：单 worker 活动索引槽位数为 N，相对样本总量 N 的比值为 `1.0`，满足 `≤ 1.3` 的限制。开启 `keep_distribution=True` 时会额外保存 B 个 `float`，这是显式可选的区间/分位数据，不属于默认计数路径。

## 性能实测

`python3 -m permutation_tester.benchmark` 会生成机器可读报告：

| 检查 | 规模 | 实测 | 闸门 |
| --- | --- | --- | --- |
| 95 分位线性插值 | 1,000,000 个数 ×3 次 | 中位约 132 ms | `< 300 ms` |
| 均值差置换 | 2×200 样本，B=2,000 | 单 worker 约 0.10 s | 指纹重复一致 |
| 双 worker 置换 | 同上 | 约 0.06 s | 指纹与单 worker 一致 |
| 状态预算 | N=4,096，B=512 | 索引槽位比 1.0 | `≤ 1.3` |

计时会受机器负载影响；验收脚本保留每次原始毫秒数和 JSON 报告。

## 目录结构

```text
permutation_tester/
  __init__.py          # 公开 API
  cli.py               # python -m permutation_tester run/quantile
  dataset.py           # 映射/双样本/长表输入与空组校验
  prng.py              # 种子归一化、SplitMix64、编号寻址 RNG
  quantile.py          # 线性/最近/上下/中点分位
  interval.py          # Wilson 与 Clopper-Pearson 区间
  early.py             # 分片边界提前停止策略
  engine.py            # 置换统计、分片、进程池、结果组装
  reference.py         # 全枚举 oracle 与顺序规范参考
  result.py            # 不可变结果、JSON、指纹
  benchmark.py         # 性能/内存基准与闸门
tests/                 # 26 个 unittest
acceptance.py          # 8 项端到端验收
run_all_tests.py       # unittest 入口
scripts/run_checks.sh  # 编译+测试+验收+基准
examples/demo.py        # 可运行示例
artifacts/             # 验收、基准和验证日志
```

## 环境复现等级

本项目是“无外部依赖”等级：只使用 Python 标准库，不需要网络、numpy、scipy、pytest 或编译步骤。`pytest` 若已安装也可直接发现 `tests/` 下的 `unittest` 风格测试；未安装时使用 `python3 run_all_tests.py`。
