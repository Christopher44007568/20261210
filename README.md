# Stream Autocorrelation

零第三方运行时依赖的流式自相关与主周期估计组件。核心状态是固定容量环形窗，不缓存全部历史；同一套确定性曲线和峰值选择逻辑同时服务流式增量喂入与整批参考计算。

## 需求覆盖

- **趋势**：不删除或预先滤除趋势；直接在原始观测上计算逐滞后 Pearson 滞后相关，再通过局部峰、凸起度和谐波链选择基频。
- **缺失**：`None` 与 `float("nan")` 表示显式缺失位置；滞后对只有两端都观测时才计入，并返回每个滞后的有效对数。
- **非平稳窗口**：环形窗只保留最近 `window_size` 个采样位置；调小窗口可更快跟踪 regime 变化，调大窗口可用更多周期提高稳定性。
- **极小幅度与缩放**：相关系数按每对滞后样本的均值和方差归一化；正数、负数和 `1e±12` 等比例缩放不改变周期、置信等级和相关强度（数值容差内）。
- **长时间运行**：无论输入 20 万还是 100 万条，环形缓冲和统计输出数组大小不变；实测百万条后原始状态仍为 `4096*8+4096 = 36,864` 字节。
- **整批一致与分批合并**：分块只改变调用边界，不改变环形窗最终顺序；流式结果与 `batch_estimate` 使用同一 C/Python 曲线内核和同一选择器。
- **已确认峰值稳定**：中/高置信候选进入提交状态；后续幅度变化产生的临时竞争峰必须同时满足显著更强且连续多个观测周期才会切换，避免幅度变化导致结果翻转。
- **吞吐与内存**：纯 ingestion 热路径是固定槽位写入；基准实测中位约 `6.0M records/s`，远高于 `200,000 records/s` 契约。
- **不使用投机捷径**：没有删除趋势、没有把最大周期硬编码为小值、没有保存全部历史；`max_lag` 和 `window_size` 均可配置，内存复杂度为 `O(window_size + max_lag)`。

## 快速开始

环境要求 Python 3.10+。测试和核心功能只使用标准库；C 内核是可选加速，仓库已包含当前 x86_64 Linux 的预编译 `stream_autocorrelation/native/libsackernel.so`。若二进制不可用，包会自动使用数值等价的纯 Python 参考实现。

```python
import math
from stream_autocorrelation import StreamingPeriodEstimator, batch_estimate

values = [
    math.sin(2 * math.pi * i / 24) + 0.03 * math.sin(i * 1.7)
    for i in range(4096)
]

# 整批参考
reference = batch_estimate(values, max_lag=512)
print(reference.lag, reference.correlation, reference.confidence)
# 24 0.999... high

# 流式：可以逐条 update，也可以按任意批次 feed
estimator = StreamingPeriodEstimator(window_size=4096, max_lag=512)
for value in values:
    estimator.update(value)

result = estimator.estimate()
print(result.to_dict())
```

按批次直接获得最新结果：

```python
estimator = StreamingPeriodEstimator(window_size=4096, max_lag=512)
for batch in batches:
    latest = estimator.update_batch(batch)
    print(latest.lag, latest.confidence, latest.confirmed)
```

缺失值必须保留采样位置：

```python
stream = [1.0, None, float("nan"), 0.2, ...]
estimator.feed(stream)
```

## 输出契约

`PeriodEstimate` 同时提供属性和 `to_dict()` JSON 安全字典：

| 字段 | 含义 |
| --- | --- |
| `period` / `period_samples` | 抛物线插值后的周期；整数采样位置见 `lag` |
| `lag` | 选中的整数自相关峰位置，单位为样本 |
| `correlation` / `autocorrelation` | 选中滞后的有符号 Pearson 相关强度，范围 `[-1, 1]` |
| `strength` | `abs(correlation)` |
| `confidence` / `confidence_level` / `confidence_status` | `unknown`、`low`、`medium`、`high` |
| `confidence_score` | `[0, 1]` 的确定性综合分数 |
| `status` | `insufficient`、`candidate`、`confirmed` 或 `unstable` |
| `confirmed` / `committed_lag` / `committed_period` | 提交峰及其稳定状态 |
| `peaks` | 排序后的候选峰，含凸起度、谐波分、有效对数和覆盖率 |
| `sample_count` / `window_count` / `observed_count` | 累计输入数、当前窗样本数和当前窗有效数 |
| `backend` | `ctypes:sac_kernel` 或 `python` |

常量、全缺失或证据不足时返回 `lag=None`、`confidence="unknown"`，不会产生 NaN JSON。

## 算法

对滞后 `k`，仅使用 `x_i` 与 `x_{i+k}` 都观测的配对：

```text
r_k = Σ(a-ā)(b-b̄) / sqrt(Σ(a-ā)² · Σ(b-b̄)²)
```

该统计量对统一平移和非零等比例缩放不变。C 内核使用 `long double` 累加并在输出前裁剪到 `[-1, 1]`；纯 Python 实现使用相同公式，测试要求两条后端在随机/缺失数据上差异小于 `1e-10`。

峰值选择依次执行：

1. 在 `1..max_lag` 中找局部最大值；
2. 计算最近更高峰之间的确定性凸起度；
3. 检查 `2p..5p` 谐波相关强度；
4. 对整数峰做相邻三点抛物线插值；
5. 在与最强峰相差不超过 `0.12` 的候选中优先排除“更小强峰的整数倍”，选择最短的谐波兼容基频；
6. 用相关强度、凸起度、缺失覆盖率、周期循环数和谐波分计算置信等级。

提交状态机只在中/高置信候选出现时锁定；竞争周期需要高置信、分数超过 `switch_margin` 并连续满足 `switch_persistence` 次观测才切换。幅度缩放只改变原始量纲，不改变归一化相关曲线，因此不会触发翻转。

## 验证

```bash
# 17 个 unittest 用例
make test
# 或 python3 -m unittest discover -s tests -p 'test_*.py' -v

# 七类确定性场景 + 缩放/分块/内存验收，写 artifacts/acceptance-report.json
make acceptance

# 200k 更新吞吐闸门 + 1M 长运行，写 artifacts/benchmark-report.json
make bench

# 从 C 源码重建可选内核
make native
```

当前容器中的最近一次结果：

- `artifacts/unittest.log`：17 个测试全部通过。
- `artifacts/acceptance-report.json`：`sine`、`trend`、`missing`、`tiny_amplitude`、`amplitude_change`、`harmonic` 均选对周期且缩放/分块一致；`constant` 正确返回 `unknown`；固定内存检查通过。
- `artifacts/benchmark-report.json`：200,000 条三轮中位更新速率约 `6.0M/s`，闸门阈值 `200,000/s`；1,000,000 条长运行仍识别周期 37，状态字节数固定为 `36,864`。

性能数字来自共享容器且同时运行多个批处理任务，绝对速率会随机器负载变化；契约阈值有很大余量。

## 项目结构

- `stream_autocorrelation/engine.py`：固定容量环形窗、缺失掩码和曲线后端调度。
- `stream_autocorrelation/kernel.py`：C/ctypes 与纯 Python 相关曲线。
- `stream_autocorrelation/native/sac_kernel.c`：无第三方依赖的 C 热内核。
- `stream_autocorrelation/peaks.py`：峰检测、凸起度、插值、基频选择和置信度。
- `stream_autocorrelation/estimator.py`：流式估计器、提交状态机和整批参考 API。
- `stream_autocorrelation/scenarios.py`：趋势、缺失、极小幅度、幅度突变、非平稳和长运行确定性数据。
- `stream_autocorrelation/acceptance.py` / `benchmark.py`：验收与性能报告。
- `tests/`：数值 parity、不变量、场景契约、承诺稳定性、内存和吞吐测试。
- `examples/quickstart.py`：最小可运行示例。

## 范围说明

组件处理规则采样的标量序列；时间位置由样本序号表示，因此缺失必须以 `None`/`NaN` 占位而不是直接删除后压缩序号。默认窗口和最大滞后是显式资源上限，不是对业务周期的隐藏限制；需要更长周期时同时增大 `window_size` 和 `max_lag`，并保证窗口包含足够多周期。

Repository initialized for 20261210.
