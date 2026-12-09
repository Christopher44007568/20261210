# infostat · 高精度熵与互信息统计器

`infostat` 是一个全新的、零第三方依赖的 Python 库（Python ≥ 3.10，标准库即可运行），
负责从多个数据分片流式估计离散随机变量的 **熵 H(X)、H(Y)、联合熵 H(X,Y)、
互信息 I(X;Y)** 以及 **条件熵 H(X|Y)、H(Y|X)** 和逐条件项分解。

它的计数层只保存精确整数计数（稀疏字典，不预分配词表），数值层使用
`math.fsum` 与抗抵消的对数比公式，对零概率、稀有类别、缺失项、超长计数和
持续更新都给出贴近 70 位 `Decimal` 参照的结果（实测最大绝对误差 `8.9e-16`，
合同阈值 `1e-10`）。分片合并是精确整数加法，与顺序无关；发布后的快照是
深拷贝的不可变视图，后续新增类别不会回溯改变它；常量（确定性）联合分布
一律得到精确的 `0` 且不产生 `NaN`/`Inf`。

## 需求对照

| 题目硬要求 | 实现位置 | 验证证据 |
| --- | --- | --- |
| 全新库，多分片估计熵与互信息 | `infostat/core.py` 的 `InformationStats`、`merge_shards`；`infostat/mathcore.py` 的 `compute_metrics` | `tests/test_correctness.py`、`acceptance.py` 第 1/5 项 |
| 误差低于 1e-10，贴近高精度结果 | `infostat/reference.py` 用 70 位 `Decimal` 独立实现同一公式；浮点核用 `fsum` + 稳定 `log_ratio` | 验收 5 个数据集最大误差 `8.882e-16`（`artifacts/acceptance_report.json`） |
| 零概率 | 未出现/计数为 0 的类别不进求和；`entropy_from_counts` 显式跳过 `n<=0`，不计算 `0·log0` | `tests/test_mathcore.py::test_zero_entries_contribute_nothing`、`test_snapshot_edges.py` 空状态 |
| 稀有类别不截断、不用历史近似 | 每个真实类别都在稀疏计数表中，报表遍历全部格子；无任何采样/截断/缓存近似 | 4000 个单例格子对照 Decimal；20000 单例 H=ln C（`test_correctness.py`） |
| 缺失项 | `None`/`NaN`/可配置缺失值；`exclude`（默认，计入缺失计数器不进分布）与 `category`（折叠为 `MISSING` 类别）两种策略 | `tests/test_snapshot_edges.py::TestMissingAndZeroHandling`；验收边界项 |
| 持续更新 | `update(x,y,count=1)` 热路径仅一次稀疏字典自增；可随时 `snapshot()`/`report()` | 基准脚本与验收吞吐项 |
| 合并顺序无关 | 只存联合计数，边际在报表时派生；合并=逐键精确整数相加（加法交换/结合） | 6 分片全部 **720 种排列** 的报表逐字段相等且浮点逐位一致（验收第 2 项） |
| 新增类别不能回溯修改已发布快照 | `Snapshot` 发布时复制计数并包 `MappingProxyType`，报表为 frozen dataclass | `test_snapshot_immutability`；验收第 3 项含代理写保护与 JSON 稳定性 |
| 常量联合分布不得得到非数 | 单格子时 `log_ratio(n,n)=0`，六个指标精确为 `0.0`；JSON 用 `allow_nan=False` | 权重 1、1e6、1e12、1e100 的常量用例全部 finite 且全零 |
| 条件项不得溢出 | 条件熵直接按单元求非负项 `p_xy·ln(n_y/n_xy)`；`log_ratio` 用 `log1p`/位长缩放，任意大整数不溢出 | 10^100 计数用例；逐条件行有限且满足 `0≤H≤ln(备选数)` |
| 更新 ≥ 500 万次/秒 | 纯 Python 类方法热路径，无 C 扩展、无批量捷径 | `artifacts/benchmark_report.json`：公开 `update` API，300 万次×5 轮中位 **5.95 M/s**（最低 5.65），门槛 PASS |
| 存储只随真实类别数增长 | 唯一状态是 `{(x,y): int}` 稀疏字典 + 少量缺失计数器；无词表数组 | 15 万真实对：字典恰为 150000 键，估算 26.2 MB，该检查点进程峰值 RSS ≈ 52 MB（验收第 6 项） |
| 稍后生成报表 | 计数先行，报表/边际/条件分解在 `snapshot()` 时一次性计算；另有 CLI 与 JSON 输出 | `python3 -m infostat.cli`、`Snapshot.conditional_breakdown()` |

## 快速开始

环境只需 Python 3.10+（开发与验证环境为 Ubuntu 24.04 / Python 3.12.3），
无需安装任何依赖，在仓库根目录直接运行：

```bash
# 一键：46 个 unittest + 8 项端到端验收 + 5M/s 吞吐门槛（约 30 秒）
bash scripts/run_checks.sh

# 或单独运行
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 acceptance.py
python3 -m infostat.benchmark --check --n 3000000 --reps 5
python3 examples/demo.py
```

库本身无需安装；在仓库根目录的 Python 进程里 `import infostat` 即可。
如需安装到环境：`pip install -e .`（`pyproject.toml` 已配置，无运行时依赖）。

## 最小用法

```python
from infostat import InformationStats, merge_shards

stats = InformationStats(base="nat")          # 也可 base="bit" / "log10" / 2
for x, y in records:                          # records: 可迭代的 (x, y)
    stats.update(x, y)                        # 热路径；分片预聚合可用 update(x, y, count=n)

report = stats.report()                       # 等价于 stats.snapshot().report()
print(report.entropy_joint)                   # H(X,Y)，nats
print(report.mutual_information)              # I(X;Y)
print(report.conditional_entropy_x_given_y)   # H(X|Y)

# 多个分片：顺序任意，结果逐位一致
shards = [InformationStats() for _ in range(4)]
merged = merge_shards(shards)                 # 也支持 Snapshot、{(x,y): count} 原始映射
snapshot = merged.snapshot()                  # 发布不可变快照

# 发布之后继续写入新类别，旧快照不变
merged.update("new_category", "new_y")
assert snapshot.report().distinct_pairs == 原数量
```

缺失值与报表：

```python
s = InformationStats(missing_policy="exclude")          # 默认：None/NaN 计入缺失计数器
s.update(None, "y")                                      # 该条不进联合分布，missing_x += 1

s2 = InformationStats(missing_policy="category",        # 或把缺失折叠成 <missing> 类别
                      missing_values=("", "NA"))

snapshot = s.snapshot()
for row in snapshot.conditional_breakdown("y"):         # 每个 y 的 H(X|Y=y) 与加权贡献
    print(row["label"], row["count"], row["conditional_entropy"], row["contribution"])
print(snapshot.report().to_json())                      # JSON 安全（无 NaN/Inf）
```

命令行生成报表（JSONL / TSV / CSV）：

```bash
printf '{"x":"a","y":"x"}\n{"x":"a","y":"x"}\n{"x":"b","y":"y","count":2}\n' \
  | python3 -m infostat.cli --base nat
python3 -m infostat.cli shard.jsonl --format jsonl --missing-policy category
printf 'a\tx\nb\ty\n' | python3 -m infostat.cli --format tsv
```

## 数学与数值契约

设联合计数为 `n_xy`、总量 `N=Σ n_xy`，边际 `n_x=Σ_y n_xy`、`n_y=Σ_x n_xy`，
库始终在自然对数下计算，输出时再除以 `ln(base)`：

```
H(X)   = -Σ_x  (n_x/N)   · ln(n_x/N)
H(Y)   = -Σ_y  (n_y/N)   · ln(n_y/N)
H(X,Y) = -Σ_xy (n_xy/N)  · ln(n_xy/N)
I(X;Y) =  Σ_xy (n_xy/N)  · ln(N·n_xy/(n_x·n_y))
H(X|Y) =  Σ_xy (n_xy/N)  · ln(n_y/n_xy)      # 每个单元项非负
H(Y|X) =  Σ_xy (n_xy/N)  · ln(n_x/n_xy)
```

数值稳健性措施（`infostat/mathcore.py`）：

- 计数始终是 Python 任意精度整数；只有报表阶段才转浮点，计数合并不损失精度。
- 所有求和走 `math.fsum`，消除逐项累加误差；实测与 70 位 `Decimal` 参照差 ~1e-15。
- 对数比 `log_ratio(a,b)` 对接近 1 的比值走 `math.log1p(-(b-a)/b)`，避免
  `ln N - ln(N-1) ≈ 1/N` 被浮点抵消（例如 `N=1e18` 时保留 `1e-18` 项）；
  超大整数通过位长缩放，`10**100` 乃至 `2**33220` 的计数都不溢出。
- 条件熵用原生非负单元公式而不是 `H(X,Y)-H(Y)` 的相减路径，因此“总熵对、
  条件项溢出/变 NaN”的情况在结构上不可能发生；报表还给出三个恒等式的
  最大残差 `consistency_residual`（实测 ~2e-16）。
- 仅对 `1e-12` 量级的舍入负噪声做归零钳制，不改变任何有数学意义的结果。

## 合并与快照语义

- **顺序无关**：分片状态的唯一权威数据是联合计数表；边际在报表时由联合表
  派生，不存在“先合并边际再合并联合”的不一致。`merge_shards`、`+`、`+=`、
  `merge_from`、`merge_counts` 全部是逐键精确整数加法；已验证 6 分片 720 种
  排列得到逐位相同的报表，以及平衡树合并等价。
- **快照不可变**：`snapshot()` 复制联合表与两张边际表，经 `MappingProxyType`
  暴露，`MetricReport` 是 frozen dataclass；采集器之后的 `update`（包括全新
  类别、加权增量）只影响新快照。快照也可以参与合并，产出新的不可变快照。
- **存储复杂度**：`O(真实不同联合类别数 + 真实不同边际类别数)`，没有按标签
  宇宙大小分配的数组；缺失计数器是常数个整数。

## 性能实测（本机）

机器：AMD Ryzen 7 9700X（8 核 16 线程），Ubuntu 24.04，Python 3.12.3。
基准直接计时公开 API `InformationStats.update(x, y)` 的普通 Python 循环
（不绑定方法、不用 C 扩展、不批量捷径），标签在计时外预生成：

| 工作负载 | 规模 | 中位速率 | 最小/最大 | 不同联合类别 | 门槛 |
| --- | --- | --- | --- | --- | --- |
| `streaming_common`（热词表 2000×5000，1 万对） | 300 万×5 轮 | **5.95 M/s** | 5.65 / 5.96 | 10,000 | ≥5 M/s PASS |
| `large_vocab`（随机 2000×2000，插入密集） | 200 万×5 轮 | 2.41 M/s | 2.33 / 2.46 | 2,110,157 | 信息项 |
| `rare_heavy`（全部单例，200 万真实对） | 200 万×4 轮 | 3.69 M/s | 3.47 / 4.07 | 2,000,000 | 信息项 |

5 M/s 门槛对应持续更新的热词表流式场景，由 `python3 -m infostat.benchmark --check`
自动判定，完整 JSON 在 `artifacts/benchmark_report.json`。插入密集/全单例
工作负载更慢是因为每轮都在扩写数百万键的大字典（缓存未命中与表扩容）；
这些场景下库仍然保持全部稀有类别精确计数、不做任何截尾或近似，速率数字
同样如实记录。验收脚本内还有一轮 200 万×3 的同门槛测量（中位 5.88 M/s）。

精度证据：`artifacts/acceptance_report.json` 记录 5 个确定性数据集
（均匀网格、种子随机计数、4000 单例稀有、10^100 常量、200 类确定性置换）
对 70 位 Decimal 参照的逐指标误差，最坏为 `8.882e-16`。

## 目录结构

```
infostat/
  core.py        # InformationStats 采集器、缺失策略、分片合并（热路径）
  mathcore.py    # 稳定对数比、熵/互信息/条件熵、逐条件分解
  snapshot.py    # Snapshot 不可变视图与 MetricReport
  reference.py   # 70 位 Decimal 高精度参照 oracle
  benchmark.py   # 吞吐/存储基准与 --check 门槛
  cli.py         # python3 -m infostat.cli 报表入口
  __main__.py    # python3 -m infostat
tests/           # 46 个 unittest（数学核、Decimal 精度、合并排列、快照与边界、CLI）
acceptance.py    # 8 项端到端验收，产出 artifacts/acceptance_report.json
examples/demo.py # 四分片合并 + 快照冻结的可运行演示
scripts/run_checks.sh
pyproject.toml
artifacts/       # 验收/基准 JSON 与验证日志（运行后生成）
```

## 验证产物

- `artifacts/acceptance_report.json`：8 项验收的通过状态与明细。
- `artifacts/benchmark_report.json`：基准原始速率、机器信息与门槛判定。
- `artifacts/validation/unittest.log`：46 个测试的完整输出。
- `artifacts/validation/acceptance.log`、`artifacts/validation/benchmark.log`：
  一键脚本各阶段日志。

所有验证均在本仓库工作区实际执行；基准与验收脚本可重复运行，不依赖网络、
pytest、numpy 或任何第三方包。
