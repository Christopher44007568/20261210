# psi · 群体稳定性指标组件（Population Stability Index）

纯 Python 标准库实现（Python ≥ 3.10，零第三方依赖）的 PSI 组件，面向
固定/动态分箱、空心桶、常量特征、极端值与多批次合并的流式场景。分箱归属、
各桶占比和最终 PSI 都与独立整批参考（线性谓词归属 + `Decimal` 高精度对数）
逐项对齐；批次切分与顺序变化不产生任何漂移；空桶以显式状态保留在报告中。

一键验证：

```bash
python3 run_all_tests.py     # 34 个 unittest + 18 项验收闸门
# 或
python3 acceptance.py         # 仅端到端验收，写 artifacts/acceptance_report.json
python3 -m psi benchmark     # 吞吐/内存闸门，写 artifacts/benchmark-report.json
bash scripts/run_checks.sh   # 单测 + 验收 + 基准
```

## 需求对照

| 题目要求 | 实现与验证 |
| --- | --- |
| 固定与动态分箱 | `BinScheme.fixed()`（内部切点）/ `BinScheme.from_edges()`（K+1 完整边）；`BinScheme.quantile()`（type-7 线性插值等频）与 `BinScheme.equal_width()`（等宽，含溢出安全插值）。验收 02/03/04/05 对 12 组随机参数 + 40 轮模糊测试逐桶比对。 |
| 分箱归属与整批参考一致 | 生产路径用 `bisect_right(cuts, x)`；`psi/reference.py` 用独立的 O(K) 线性谓词 `sum(c <= x)` 与 `Decimal.ln` 重算。随机试验中切点逐位相同、计数完全相等，PSI 最大绝对差 `4.4e-16`（容差 `1e-9`）。 |
| 各桶占比一致 | 报告 `base_proportion/current_proportion = count / 真实总量`，不做任何平滑改写；验收 11 逐桶断言比例误差 `<1e-15` 且比例和为 1。 |
| 最终稳定性值一致 | 默认 `epsilon` 零值策略与 `decimal_psi` 参考一致；另提供 `strict`（单侧空桶返回 `inf` 并标记 `psi_finite=false`）与 `smooth`（对称计数平滑）策略，均有独立参考对照（验收 10）。 |
| 批次顺序变化不能漂移 | 长期状态只有定长整数计数，合并是元素级整数加法（可交换、结合）。验收 06 对 4 种批次排列（正序/逆序/置换/批内洗牌）比较完整报告 JSON，签名完全相同；验收 07 比较分片流式、一次性、跨 tracker 合并三条路径。 |
| 多批次合并 | `PSITracker.update_many()` 逐批累加；`BinHistogram.merge()`/`PSITracker.merge()`/`PSI.merge()` 合并同分区状态；`PSI.from_batches()` 从批次构造；`state_dict()/from_state_dict()` 支持序列化恢复。不同分区合并直接报错，杜绝错箱合并。 |
| 空心桶纳入明确状态 | 每个桶都出现在 `report.bins`（长度恒为 K，索引 `0..K-1`），状态机为 `populated / base_empty / current_empty / both_empty / structural_empty`。切点重复导致的区间空桶标记 `structural_empty`（如常量特征 10 桶中有 8 个结构空桶），绝不删除或合并（验收 08/09）。 |
| 常量特征 | 全常量参考使所有分位数切点相等，通用归属规则把常量值确定性落入尾桶，其余桶显式空心；常量-常量 PSI 为 `0`；常量基线对向下漂移的电流批给出与参考一致的 PSI（验收 09 + 单测）。 |
| 极端值 | 两端开区间尾桶吸收 `±1e308`、`±sys.float_info.max` 量级、`±inf`、超大整数（`10**400`）和切点邻域浮点；等宽/分位数插值带溢出回退，不产生 `inf` 切点。验收 02/05/11 断言样本总数守恒（无尾部丢弃）。 |
| 更新 ≥ 100 万次/秒 | 热路径为紧循环 + C 实现 `bisect` + 定长列表自增，无样本留存。本机（Python 3.12.3，16 核）公开 API `PSITracker.update_many` 100 万行/轮 ×5 轮中位约 **1650 万 updates/s**，闸门 `1,000,000` 有约 16 倍余量（验收 15）。 |
| 分箱状态内存固定、不随历史批次数增长 | 每特征状态 = K 个计数 + K-1 个切点（O(F·K)），不保存样本/批次。`state_size_bytes()` 可测；同一 64 万样本切 100 批 vs 10000 批，计数与状态字节数完全相同（K=6 时均为 500 字节；16 特征×10 桶状态约 24.7 KB）（验收 14）。 |
| 允许一次额外边界校验 | `BinScheme.audit_boundaries()` 对每个切点用线性谓词复核归属并探测 `nextafter` 邻值；方案构造与验收 03 执行该检查；热路径保持单次二分。 |
| 禁止合并空桶/忽略尾部/改分母凑阈值 | 代码与验收均无这些路径：K 恒定、尾桶开放、分母恒为 `sum(counts)`；验收 11 重算 PSI 必须等于报告值。阈值分类仅用于 `level` 标注，不回写任何计数。 |
| 平均值合格但单特征错箱仍判失败 | 验收 12 构造 6 个稳定特征（均值 PSI `≈0.043 < 0.1`）+ 1 个边界密集的陷阱特征：逐特征计数与参考精确一致，陷阱特征 PSI `≈0.252` 判 `unstable`，`report.level`/`unstable_features`/`psi_max` 均暴露它；并用错误的 `bisect_left` 约定证明陷阱计数确实对边界规则敏感（错箱可被检出）。 |

## 统计口径

设基线（参考）第 k 桶计数 `b_k`、当前（监控）第 k 桶计数 `c_k`，
`N_b = Σ b_k`、`N_c = Σ c_k`，原始占比 `p_k = b_k/N_b`、`q_k = c_k/N_c`：

```text
PSI = Σ_k (q_k - p_k) · ln(q_k / p_k)
```

PSI 非负（Gibbs 不等式）。阈值沿用风控常用带：`< 0.10` 稳定（`stable`），
`[0.10, 0.25)` 关注（`watch`），`≥ 0.25` 显著漂移（`unstable`），阈值可配。

**分箱归属约定（与参考实现的契约）**：K 个桶保存 K-1 个内部切点 `c`，
两端开放以容纳极端值：

- 桶 0：`x < c[0]`
- 桶 i：`c[i-1] <= x < c[i]`（`1 ≤ i ≤ K-2`）
- 桶 K-1：`x >= c[K-2]`

即 `bin(x) = bisect_right(cuts, x)`，切点上的值归右侧桶，与 numpy/pandas
内部边的半开 `[edge_i, edge_{i+1})` 语义一致；超出显式边范围的样本进入首尾
尾桶而不是被丢弃。切点允许相等（仅动态分箱在大量并列/常量时出现），此时
相邻等切点之间的区间为空，对应桶保留为 `structural_empty`。

**零桶策略**（`zero_policy`）：

- `epsilon`（默认，`zero_epsilon=1e-12`）：差值用原始占比，仅对数参数把零
  替换为 `eps`；双侧皆零时项为 0。占比与分母始终是原始值。
- `strict`：任一单侧空桶时数学 PSI 发散，项记 `+inf`、`psi_finite=False`、
  `level=non_finite`，不静默平滑。
- `smooth`：对称计数伪计数 `alpha`（默认 1.0）的 Laplace 平滑分布参与
  公式；报告仍展示原始计数与原始占比。

求和使用 `math.fsum`，桶序固定，因此同一份计数无论批次如何合并，浮点结果
逐位一致。多特征聚合提供 `max`（默认，最严格）、`mean`、`rms` 三种便捷视图，
但完整的逐桶明细始终保留在 `report.features[*].bins`。

## 快速使用

```python
from psi import PSI, BinScheme, psi_score

# 1) 一次性单特征：动态等频分箱 + 整批参考
psi = psi_score(baseline_values, current_values, n_bins=10, strategy="quantile")

# 2) 固定业务边（内部切点；切点值归右桶）
scheme = BinScheme.fixed([0.2, 0.4, 0.6, 0.8], n_bins=5, name="debt_ratio")

# 3) 多特征流式 + 多批次合并（动态/固定可混用）
monitor = PSI(
    n_bins=10,
    strategy="quantile",
    schemes={"debt_ratio": scheme},   # 该特征用固定边，其余动态拟合
    zero_policy="epsilon",            # 或 "strict" / "smooth"
    aggregation="max",
)
monitor.fit_baseline({"age": base_age, "credit_score": base_score,
                      "debt_ratio": base_debt, "product_line": [7.0] * n})
for batch in current_batches:        # 任意顺序、任意切分
    monitor.update_current(batch)    # 支持 dict 列 / 行映射 / 行序列

report = monitor.report()
print(report.level, report.psi_max)  # 整体最坏特征判定
for feature in report.features:
    print(feature.name, feature.psi, feature.level,
          [(b.index, b.status, b.base_count, b.current_count) for b in feature.bins])

# 4) 两个分片监控器合并（计数相加，顺序无关）
monitor_a.merge(monitor_b)

# 5) 状态导出/恢复（状态只有定长计数，不含历史样本）
restored = PSI.from_state_dict(monitor.state_dict())
```

输入形状：`{特征名: 数值序列}`、`[{"f": v}, ...]` 行映射、`[[v, ...], ...]`
行序列（配合 `feature_names`），或单个数值序列（默认特征 `feature_0`）。
`None`、`NaN` 与常见缺失标记计入每侧 `invalid` 显式计数，不进入有序桶分母。

也提供按全称导入的别名模块与类别名：

```python
from population_stability import PopulationStabilityIndex, psi_score
from psi import PsiEstimator, PsiMonitor, PSIAccumulator, compute_psi
```

命令行：

```bash
python3 -m psi demo                      # 确定性多特征示例，输出完整报告
python3 -m psi score --input data.json --output report.json
# data.json: {"baseline": [..] 或 {feat:[..]}, "current": ...,
#             "n_bins": 10, "strategy": "quantile", "cuts": [..] 或 {feat:[..]}}
python3 -m psi benchmark --json artifacts/benchmark-report.json
```

## 实测证据（本机）

- 环境：Python 3.12.3、Ubuntu 24.04（WSL2）、16 CPU；仅标准库。
- `python3 -m unittest discover -s tests`：**34 个测试全部通过**。
- `python3 acceptance.py`：**18/18 闸门通过**，报告见
  `artifacts/acceptance_report.json`。
- 吞吐（`artifacts/benchmark-report.json`）：公开 `PSITracker.update_many`
  路径 100 万行/轮 ×5 轮，速率 `13.95M–16.46M updates/s`（同机并行任务
  干扰下仍有一轮偏低），中位 `16,427,982 updates/s`（闸门
  `1,000,000`，约 16 倍余量）；单行 `update()` 约 `11.7M/s`；
  16 特征 ×25 万行批量更新约 `10.4M` 特征更新/秒。
- 精度：12 组参数化差分 + 40 轮随机模糊（K=2..20、三种策略/零策略、随机
  批次切分、含极端值），切点逐位一致、计数全相等，PSI 对 `Decimal` 参考
  最大绝对差 `4.4e-16`。
- 内存：K=6 直方图状态 `500` 字节，100/1000/10000 批相同；同一 64 万样本
  切 100 批（每批 6400）与 10000 批（每批 64）计数与状态字节完全一致；
  16 特征 × K=10 监控状态约 `24.7 KB`，随 `F·K` 线性增长。
- 示例输出：`examples/sample-report.json`（年龄漂移特征 PSI≈0.379 判
  `unstable`，常量 `product_line` PSI=0 且 9 个空桶显式列出）。

## 目录结构

```text
psi/
  model.py        # 报告数据结构、桶状态/等级常量、JSON 安全序列化
  bins.py         # BinScheme：固定/完整边/等宽/分位数、归属、边界审计
  core.py         # PSI 公式、三种零桶策略、逐桶报告组装
  histogram.py    # BinHistogram：K 个定长计数、热路径更新、精确合并、状态字节
  inputs.py       # dict/行映射/行序列/缺失标记规范化
  tracker.py      # PSITracker 单特征流式状态、PSI 多特征门面、一次性 API
  reference.py   # 独立整批参考：线性谓词归属 + Decimal PSI
  benchmark.py    # 吞吐闸门、固定内存对照、报告生成
  cli.py          # python -m psi score|benchmark|demo
  __init__.py     # 公共 API 与别名
tests/test_psi.py          # 34 个 unittest
acceptance.py              # 18 项端到端验收闸门（写 artifacts/acceptance_report.json）
run_all_tests.py           # 单测 + 验收一键入口
run_tests.sh / scripts/run_checks.sh
examples/quickstart.py      # 多批次多特征示例
examples/sample-report.json # 示例产物
population_stability.py     # 全称导入别名模块
pyproject.toml / conftest.py
```

## 语义边界与反作弊约定

- 组件不提供、也不允许通过“合并空桶、删除/截断尾部样本、修改分母或平滑
  计数”来把 PSI 压到阈值内；`level` 只是只读判定，阈值参数不影响计算。
- 动态分箱的边在基线参考上一次性拟合（确定性排序 + type-7 分位数），之后
  所有批次只做固定边归属与计数；流式状态不保存拟合样本。
- `strict` 策略下任一单侧空桶即 `inf`/`non_finite`，把“分布完全不重叠”
  显式暴露为最强不稳定信号，而不是用小 epsilon 掩盖。
- 多特征报告永远保留逐特征、逐桶明细；`mean` 仅为便利聚合，验收专门验证
  均值合格时单特征错箱/漂移仍会被 `max` 与逐特征结果判失败。
- 数值结论面向确定性与可复现：相同输入（含批次顺序）产出相同 JSON；浮点
  末位差异在验收容差 `1e-9` 内，计数与归属为精确整数/谓词比较。
