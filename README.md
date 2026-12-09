# 分层风险比较工具 `stratified_risk`

零第三方依赖的流式分层风险比较组件。事件表按层拆散、分片乱序到达时，工具只维护实际出现的 `(层, 类别)` 稀疏计数；任意分片边界、行顺序与喂入顺序都与整表一次计算严格一致，并对零事件列、单样本层、零暴露单元和负计数给出显式结果。

## 需求对照

- **乱序分片一致**：状态只有整数可加计数 `events` / `exposure`，`update` 不依赖顺序；验收用“按层拆分 + 固定种子乱序片序 + 片内随机切块”的同一工具与整表报告做整字典比对，另测全局乱序和分片 `merge` 两条路径，结果完全相等。
- **计数 / 方向 / 区间**：每个 `(layer, category)` 单元输出事件数、暴露数、风险与 Wilson 区间；每层两臂输出风险比 `RR`、方向（`higher` / `lower` / `equal` / `indeterminate`）和 95% 区间上下界，区间与验收脚本内独立公式交叉核对（相对误差 < 1e-9）。
- **边界明确**：零事件列走 Haldane–Anscombe `+0.5` 修正得到有限保守区间；单样本层、零暴露单元有独立 `status` 与告警；只有一个类别时返回 `missing_cell` 且 `upper=null`，绝不补默认对照；负计数抛 `RiskDataError`（CLI 退出码 2）。
- **吞吐闸门**：热路径为紧凑嵌套字典 + 可变计数列表，纯标准库实现。基准以“单次 `update` 处理 500 万条”为闸门，重复 3 次取中位：本机（16 vCPU、多会话共享容器）最终一次 `run_all.sh` 实测速率 `[8.34, 7.87, 7.78]`M 条/秒，中位 **7.87M**、最低 7.78M，仍高于 5M 闸门约 1.57 倍；100 万条小批诊断中位 9.13M（五次稳定在 8.81–9.19M），同一累加器持续喂入 8.98M，个体三元组路径中位 10.4M。共享机器上的瞬时竞争会带来波动，但各口径均稳定超过闸门。
- **资源随组合增长**：不预分配层×类别网格，不缓存原始表；40,000 个实际组合（20,000 层 × 2 类）精确建出 40,000 个单元，状态约 297 字节/单元（40k 单元状态约 11.9MB）；组合数扩大 100 倍时状态字节扩大 98.3 倍（线性）。基准进程最大 RSS 约 533MiB，主要来自已物化的 500 万条输入批次，工具自身状态仅占其中很小部分。
- **反作弊约束**：不用默认计数盖空层、不跨层聚合（键含层）、不遗漏任何出现过的单元；区间端点始终在合法域内（RR 区间恒正有限，组风险 Wilson 裁剪到 `[0,1]`），报告可 `json.dumps(..., allow_nan=False)` 严格序列化。

## 环境

- Python 3.10+（开发与验证环境为 Python 3.12.3，Ubuntu 24.04，16 vCPU）。
- 仅用标准库，无需 `pip install`、无网络依赖。在仓库根目录直接 `python3 -m stratified_risk ...` 即可；也可 `pip install -e .` 获得 `stratified-risk` 命令。

## 快速开始

```python
from stratified_risk import StratifiedRisk

tool = StratifiedRisk(confidence=0.95)          # 也可传 reference="control" 或 pair=("treatment","control")
tool.update([
    ("age_18_39", "treatment", 80, 100),       # (层, 类别, 事件数, 暴露数)
    ("age_18_39", "control",  40, 100),
    ("age_65_plus", "treatment", 0, 120),      # 零事件列：自动修正并标注
    ("age_65_plus", "control",  30, 120),
])
report = tool.result()
for comp in report["comparisons"]:
    print(comp["layer"], comp["direction"], comp["risk_ratio"],
          comp["ci_low"], comp["ci_high"], comp["status"])
```

按题面评估方式跑可运行演示：

```bash
python3 examples/evaluation_scenario.py   # 拆层 -> 乱序 -> 切块喂入 -> 与整表比对
python3 examples/quickstart.py              # 三种边界层的输出示例
```

## 输入契约

`StratifiedRisk.update(records)` 接受记录可迭代对象，按首条记录自动识别形态：

| 形态 | 示例 | 含义 |
| --- | --- | --- |
| 聚合四元组（最快） | `("L1", "treatment", 80, 100)` | 层、类别、事件计数、暴露计数 |
| 个体三元组 | `("L1", "treatment", 1)` | 每行一个暴露单元，末位为 0/1 事件标志，暴露按 1 累加 |
| 字典行 | `{"layer": "L1", "group": "treatment", "events": 80, "exposure": 100}` | 列名自动别名识别 |
| 二元组 | `("L1", "treatment")` | 不猜测含义，直接报 `RiskDataError` |

字典/文件列名支持中英文别名：层（`layer`/`stratum`/`分层`/`层`）、类别（`category`/`group`/`arm`/`类别`/`分组`）、事件（`events`/`event`/`event_count`/`事件数`/`发生数`）、暴露（`exposure`/`n`/`sample`/`denominator`/`count`/`样本数`/`暴露数`/`分母`）。CSV/JSONL/JSON 文件用 CLI 或 `stratified_risk.io.iter_table_tuples` 读入，流式进入累加器，不整表缓存。

命令行：

```bash
python3 -m stratified_risk analyze events.csv \
  --layer-col layer --category-col group \
  --events-col events --exposure-col exposure \
  --reference control --confidence 0.95 --output artifacts/report.json
```

CSV 示例列：`layer,category,events,exposure`；JSONL 每行一个字典。负计数时 CLI 向 stderr 输出 `RiskDataError` JSON 并以退出码 2 结束。

## 输出契约

`result()` 返回 JSON 安全字典：

- 顶层：`tool`、`version`、`confidence`、`record_count`、`layer_count`、`cell_count`、`status_counts`、`layers`、`comparisons`。
- `layers[]`：`layer`、`category_count`、`categories`（排序）、`total_events`、`total_exposure`、`single_sample_layer`、`groups[]`、`comparisons[]`。
- `groups[]`：`category`、`events`、`exposure`、`risk`、`risk_ci_low/high`（Wilson）、`zero_event`、`zero_exposure`、`count_anomaly`。
- `comparisons[]`：`numerator_category`、`denominator_category`、`orientation`、`events=[分子臂, 分母臂]`、`exposure=[...]`、`risk_numerator`、`risk_denominator`、`risk_ratio`（无限/未定义时为 `null` 并带 `risk_ratio_kind`）、`direction`、`direction_sign`、`ci_level`、`ci_method`、`interval_corrected`、`ci_low/ci_high`（别名 `lower/upper`）、`rr_ci_low/high`、`rd_ci_low/high`、`status`、`warnings`。

方向以分子臂相对分母臂定义；默认自动识别 `treatment/control`、`实验/对照`、`1/0` 等约定方向，无法识别时按类别键稳定排序并在 `orientation` 中显式写明。也可用构造参数 `reference="control"`（每个其他类别对它比较）或 `pair=("treatment","control")` 固定。

## 统计与边界语义

- 正常四格（两臂事件与暴露均为正）：对数 RR 的 Wald 区间
  `log RR ± z·sqrt(1/e₁ − 1/n₁ + 1/e₀ − 1/n₀)`，`z` 由置信水平反查正态分位数（95% 为 1.959964）。手算样例 `(80/100 vs 40/100)`：RR=2.0，95% CI≈`[1.543, 2.592]`，测试容差 2e-3。
- 零事件/零暴露导致原始公式未定义：对 2×2 四格各加 0.5（Haldane–Anscombe）后计算同一对数区间，`ci_method="log_rr_wald_haldane_anscombe_0.5"`。这正是“为区间宽度多保留一些计数”：区间更宽且保守，端点仍为有限正值；报告中的真实计数与真实点估计不变。
- 状态优先级：`missing_cell`（层内缺比较臂，不补默认）→ `single_sample`（两臂总暴露 ≤ 1）→ `zero_exposure`（某臂暴露为 0）→ `zero_event`（某臂事件为 0）→ `ok`。
- 两臂都零事件：方向 `equal`、RR 为 `null`，修正区间仍给出有限上下界；分母臂零事件而分子臂有事件：`risk_ratio=null`、`risk_ratio_infinite=true`、方向 `higher`。
- 每个组的风险另给 Wilson 得分区间：零事件 `e=0,n=100` 上界 ≈ 0.0370；`n=0` 时返回 `[0,1]`。

## 验证与产物

```bash
make test          # 22 个 unittest：计数一致、乱序/切块/合并、稀疏性、边界、错误、CLI
make acceptance    # 22 项端到端检查 -> artifacts/acceptance-report.json
make bench         # 5M 条/秒闸门 + 高基数资源 -> artifacts/benchmark-report.json
bash run_all.sh    # 以上全部并保存 artifacts/unittest.log、acceptance-run.log、benchmark-run.log
```

当前容器最近一次结果（详见 `artifacts/`）：

- `artifacts/unittest.log`：22 个测试全部通过。
- `artifacts/acceptance-report.json`：`all_ok=true`，22/22 检查通过。
- `artifacts/benchmark-report.json`：闸门（3 次 500 万条单次更新）中位 `7,865,784` 条/秒、最低 `7,775,752`（闸门 5,000,000，通过）；1M 分批诊断中位 `9,131,930`；持续同器 `8.98M`；高基数 40,000 组合速率 `5.36M`、精确稀疏、`296.9` 字节/单元；个体三元组中位 `10.4M`。

## 项目结构

```text
stratified_risk/
  __init__.py      # 公共 API：StratifiedRisk / analyze_table / 别名
  accumulator.py    # 稀疏嵌套字典热路径、校验、merge、状态字节估算
  records.py       # 记录形态识别、列名别名、计数强制转换
  stats.py         # 正态分位、Wilson、RR/RD 区间、零格修正、方向与状态
  report.py        # 层内方向选择与确定性报告组装
  io.py            # CSV/JSONL/JSON 流式读取
  cli.py           # analyze / benchmark 子命令
  benchmark.py     # 吞吐与资源基准
tests/             # unittest 套件
examples/          # quickstart 与题面评估场景演示
acceptance.py      # 端到端验收，写 artifacts/acceptance-report.json
run_all.sh / Makefile / run_tests.sh / run_acceptance.sh / run_benchmark.sh
```

## 设计取舍

- 单线程、确定性：计数求和与顺序无关，报告只依赖最终整数计数，便于乱序评估复现。
- 不做跨层合并（如 Mantel-Haenszel 汇总）：题面明确把“混合不同层”列为失败模式，工具按层分别给结论。
- 不为未知 schema 猜测默认值：二元组缺事件信息、字典缺事件列、负计数都显式报错而不是静默填充。
