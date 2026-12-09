# 留一残差异常统计组件 (`loo_residual/`)

纯 Python 标准库实现的加权、缺失感知、可增量更新的留一（Leave-One-Out, LOO）残差异常统计组件。它面向小样本、常量列、缺失值、样本权重和流式更新；最终报告按稳定样本身份返回，同一份数据换序不会改变告警集合和异常排序。

## 需求对照

| 题目要求 | 实现方式与验证 |
| --- | --- |
| 每个样本删除自身影响后与重新计算参考一致 | `loo_residual/stats.py` 用 O(F) 充分统计量和精确 LOO 代数扣减自身权重；`loo_residual/reference.py` 显式遍历除目标外的每个样本。`tests/test_loo_residual.py` 对随机加权、缺失、重复数据逐特征比较均值、残差、方差、尺度和 z 分数，测试容差 `1e-9`；基准实测最大相对误差约 `3.5e-14`。 |
| 小样本 | `n=1` 时 LOO 集合为空，返回 `supported=false`、分数 0，不崩溃也不伪造残差；`n=2` 时唯一留一样本使 LOO 方差为 0，严格策略将非零残差列为常量尺度异常。 |
| 常量列 | LOO 方差为 0 且残差非零时标记 `constant_exclusion=true`，严格策略给出 `inf` 分数；可用 `zero_scale_policy="global_floor"` 改为有限正则分数。全常量列所有残差和分数为 0。 |
| 缺失值 | 缺失按特征局部处理：该样本在该特征上不进入权重、均值和二阶矩；其他特征仍正常参与。支持 `None`、`NaN`、空字符串、`null`、`NA`、`.` 等缺失标记。 |
| 权重 | 每个观测贡献 `weight`、`weight*x` 和 `weight*(x-mean)^2`；零权重不改变统计量但样本仍出现在报告中，负权重直接拒绝。权重不会被转换成去重后的行数。 |
| 增量更新 | `WeightedLOOAccumulator` 维护每特征 `weight_sum/mean/m2/origin/present_count`，提供 `update()`、`update_many()`、`update_and_score()` 和状态导出/恢复。长期状态数组长度只等于特征数 F，不缓存样本行。 |
| 单次更新 p99 `< 5 ms` | 默认基准 D=64、3000 次单行更新，本机实测 p99 约 `0.026 ms`、均值约 `0.014 ms`；200 次 64 行批量更新（共 12800 行）p99 约 `1.5 ms`。完整结果见 `artifacts/benchmark-report.json`。 |
| 状态大小只随特征数增长 | 状态只有 O(F) 数组；测试比较加入 100 与 1000 个样本后的 `state_size_bytes()`，结果相同；D=16/64/256 的状态字节数随 F 增长。 |
| 缩放/平移不改变异常排序 | LOO z 分数是残差除以 LOO 尺度；仿射变换 `x'=a*x+b` 下残差乘 `a`、尺度乘 `|a|`，z 和聚合排序不变。测试覆盖正负缩放、平移和大尺度变换。 |
| 重复样本身份不能混淆 | 所有计算按输入位置和 UID 索引，不按值建字典或去重。完全相同的两行是两个 `Sample`，各自只扣除自身那份权重；测试验证重复行分别出现在报告中。 |
| 换序后告警必须相同 | 报告按 UID 对齐，再按 `(-score, uid, index)` 生成确定性排名；置换测试比较告警集合、分数漂移和分位截断值。 |
| 禁止永久删除样本 | 报告行数始终等于输入行数，包括缺失、零权重、极端值和重复样本；没有删除、采样或截断路径。 |
| 禁止近似所有残差为零 | 快速路径是精确充分统计量公式，不是残差置零；测试断言非恒定数据中有大量非零残差，并与独立参考逐值对齐。 |
| 禁止改变权重含义 | 权重始终作为加权充分统计量和 LOO 扣减项；测试验证 `[0,10,20]` 配权重 `[1,1,3]` 的目标 LOO 均值为 `17.5`，以及零权重极端行不影响统计。 |

## 数学口径

对特征 j，状态维护加权总权重 `W`、平移坐标均值 `μ` 和加权离差平方和 `M2 = Σ w_i(x_i-μ)^2`。对于已包含在状态中的目标样本 `(x_i,w_i)`，令 `W_- = W-w_i`：

`r_i = x_i - μ_- = (x_i-μ) W/W_-`

`M2_- = M2 - (W_- w_i/W) r_i^2`

`σ_-^2 = max(0,M2_-)/W_-`

严格 LOO z 分数为 `|r_i|/σ_-`。当 `σ_-=0` 且 `r_i!=0` 时，说明其他样本在该常量列上完全一致而目标破坏常量性，组件返回 `inf` 并告警；公式相减产生的浮点误差内残差会归零，避免把精确常量误判为极小方差。

多特征聚合默认取各特征分数最大值，也支持 `rms` 和 `mean`。默认阈值为 `3.0`，也可使用 `alert_quantile` 做确定性最近秩分位告警。

## 快速使用

```python
from loo_residual import analyze_rows

rows = [
    [12.1, 0.020, 7],
    [11.8, 0.018, 7],
    [12.4, 0.022, 7],
    [96.0, 0.025, 7],
    [12.3, 0.021, 9],
]
ids = ["s0", "s1", "s2", "latency-out", "constant-out"]

report = analyze_rows(
    rows,
    ids=ids,
    feature_names=["latency_ms", "error_rate", "region_constant"],
    threshold=3.0,
    aggregation="max",
)

print(report.ranking)
print(report.alert_ids)
for row in report.rows:
    print(row.uid, row.score, row.alert, row.reasons)
```

支持数值序列、并行 `ids/weights`、映射行、按特征名组织的映射，以及 CLI 的 JSON/CSV。映射行示例：

```python
{"id": "x", "values": [1, 2], "weight": 2.0}
```

增量更新：

```python
from loo_residual import LeaveOneOutResidualDetector

detector = LeaveOneOutResidualDetector(feature_names=["a", "b"], threshold=3.0)
for batch in batches:
    detector.update_many(batch["rows"], weights=batch["weights"], ids=batch["ids"])

# 最终顺序无关报告：用同一批行从 O(F) 状态扣减每个样本自身贡献。
report = detector.evaluate(all_rows, weights=all_weights, ids=all_ids)

# 逐行流式评分时，对“此前已见样本”计算因果 LOO。
stream_result = detector.update_and_score(row, weight=1.0, sample_id="new-1")
```

长期状态只保存 O(F) 统计量，不保留历史行；对旧样本做最终 LOO 报告时，`evaluate()` 需要再次传入对应行。一次性批处理直接使用 `analyze_rows()`。

## 命令行与验收

```bash
python3 -m loo_residual check --input examples/sample.json --output artifacts/sample-report.json
python3 -m loo_residual check --input examples/sample.json --format summary
python3 -m loo_residual benchmark --json artifacts/benchmark-report.json
./run_tests.sh
```

`./run_tests.sh` 会运行 21 个单元测试和 8 项基准检查，并写入 `artifacts/acceptance-report.json`。示例输入 `examples/sample.json` 的结果是 `constant-column-outlier` 与 `latency-outlier` 告警，排序前两位分别为常量列异常和高延迟异常；完整输出见 `examples/sample-report.json`。

## 目录

- `loo_residual/model.py`：报告数据结构与 JSON 序列化。
- `loo_residual/parsing.py`：输入规范化、缺失标记和权重校验。
- `loo_residual/stats.py`：O(F) 加权状态、稳定 LOO 代数和状态恢复。
- `loo_residual/reference.py`：显式重算的独立参考 oracle。
- `loo_residual/detector.py`：检测器、评分、聚合、告警、排序和 API 别名。
- `loo_residual/io_utils.py`、`loo_residual/cli.py`：JSON/CSV 与命令行。
- `loo_residual/benchmark.py`：正确性、换序、仿射、重复、状态和延迟审计。
- `tests/test_loo_residual.py`：21 个单元测试。
- `run_acceptance.py`、`run_tests.sh`：一键验收。

## 实测结果

- Python 3.12.3 / Ubuntu 24.04；仅使用标准库。
- 21 个测试全部通过，8 项基准检查全部通过。
- D=64、3000 次单行更新：p99 约 `0.026 ms`，门限 `5 ms`。
- D=16/64/256 状态估计字节数约 `3922/14626/57694`；D=32 时样本数 100 与 1000 的状态字节数相同。

## 语义边界

- 权重表示相对重要性或复制权重；默认方差为加权总体方差，分母是留一正权重和。
- 严格默认策略会把“其他样本完全常量、目标不同”视为无穷 z 异常；需要有限分数时使用 `zero_scale_policy="global_floor"` 与 `regularization_floor`。
- `n=1` 没有留一集合，组件显式标记支持不足，不返回虚构残差。
- 极端浮点仿射变换可能造成末位分数漂移；题目要求的排序和告警不变量由测试与基准单独验证。
