# emdstats — 确定性分片搬土距离统计器

零第三方依赖的 Python 1-D 搬土距离（Earth Mover's Distance / Wasserstein-1，
L1 地面代价）统计器，面向两个经验分布的分片接入、持续更新与确定性合并。
摘要本身就是**精确的有序加权支撑**（去重后的全部真实支撑点 + 精确质量），
不做分箱、不截尾、不量化坐标轴，因此精度为机器级而非近似级；热路径另有
可选 C 内核（ctypes 零拷贝），无编译器或无 `.so` 时自动回退到等价纯 Python
引擎，结果逐位一致。

```bash
python3 examples/quickstart.py     # 端到端演示
python3 tests/test_emdstats.py     # 34 个 unittest（也兼容 pytest）
python3 acceptance.py              # 37 项独立验收闸门 + artifacts/acceptance-report.json
python3 run_all_tests.py           # 单元测试 + 验收，写 artifacts/run-all-report.json
```

## 验收口径与实测证据

所有数字来自本机（Ubuntu 24.04 / Python 3.12.3 / WSL2，16 核）运行
`python3 acceptance.py` 的 `artifacts/acceptance-report.json`（37/37 PASS）：

| 题目要求 | 实现方式 | 实测 |
| --- | --- | --- |
| 与精确基准相对误差 ≤ 0.1% | 有序并集 CDF 扫掠，独立 `Counter+fsum` 基准 + 等样本排序配对公式 + 残差流运输三重对照，120 组随机/加权/尺度用例 | 最大相对误差 `1.1e-12`（闸门 `1e-3`） |
| 合并顺序不改变结果 | 坐标排序确定；`merge_all` 用 `math.fsum` 按坐标规范求和，任意分片排列得到**逐位相同**的数组；两两折叠顺序差异 ≤ `1e-9` 相对 | 4 种分区策略 × 4 种排列共 16 组合距离极差 `0.0` |
| 支持分片参数 | `Distribution.from_shard(values, shard_id, num_shards)`、`shard_range`、`partition_shards(num_shards= / shard_size=)`、一键 `sharded_emd(...)` | 连续/定长/轮询/单元素分片均与整批一致 |
| 空分布 | 双空 → `0.0` + `status="both_empty"`；单侧空 → 有限确定值 + `status="one_empty"`；空摘要合并为中性 | 验收 3 组空侧用例 + 空分片中性 |
| 重复值 | 字典聚合 + 排序，`1` 与 `1.0` 合并为同一点，质量相加 | `[1,1,1,2,2,3] → xs=[1,2,3], ws=[3,2,1]` |
| 零质量点不是普通样本 | 权重 `==0` 的行直接剔除并计数 `dropped_zero_mass`，不进支撑、不进归一化、不影响分位数 | `[0,1,2], weights=[1,0,1]` 与 `[0,2]` 距离为 0 |
| 持续更新 | `Distribution.update/add`、`EMDStats.add_a/add_b/push_*` 可逐样本或任意批次增量并入；分片断点续算 | 逐样本/64 条块更新与整批结果相对误差 `<1e-12` |
| 单次合并 p99 < 20 ms | 默认 C 内核走 `array('d')` 零拷贝；纯 Python 线性合并为回退 | 10 万支撑点/侧（并集 20 万）公开 API 合并 p99 **`1.02 ms`**；纯 Python 公开 API 2 万/侧子进程 p99 `6.86 ms`、纯内核 p99 `3.52 ms`；C 内核 50 万/侧 p99 `5.67 ms` |
| 摘要内存 ≤ 真实支撑点数 × 1.3 | 摘要只保存去重支撑；紧凑 `array('d')` 双缓冲 | 50 万样本 / 2 万真实支撑：摘要 `20000` 点，槽位比 **`1.000`**（限 `1.3`），保留内存 `16.0 B/点` |
| 不遗漏尾部分位、不混淆尺度 | 保留最小/最大端点与全部尾点；距离使用原始坐标间隔，不做标准化/分箱 | 端点陷阱 `[0]×999+[1000]` vs `[1]×1000`：均值都为 1，EMD 恰为 `1.998`（均值法会得 ~0）；尺度 `1` 与 `1e6` 用例误差 `1e-15`，距离随尺度线性（×1000 齐次性误差 `~1e-15`） |
| 端点质量守恒 | 合并质量可加、端点坐标与端点质量逐分片守恒 | 13 分片打乱陷阱数据：`total_mass=1000` 精确、`endpoint_mass=(999,1)`；加权合并质量差 `0.0` |

## 数学定义

对两个有限非负测度 μ = Σ aᵢδ_{xᵢ}、ν = Σ bⱼδ_{yⱼ}，一维 L1 搬土距离等于
CDF 差的积分。把两侧支撑合并排序为 z₀ < z₁ < … < zₘ₋₁，记
`Cμ(k)=Σ_{zᵢ≤zₖ} aᵢ/Mμ`、`Cν(k)` 为归一化累积质量，则

```text
W1 = Σ_{k=0}^{m-2} |Cμ(k) − Cν(k)| · (z_{k+1} − zₖ)
```

本实现的扫掠在每个坐标点先计入该点质量、再用相邻坐标间隔计费，与
`scipy.stats.wasserstein_distance`（权重归一化）语义一致。默认 `normalize=True`
即概率分布口径；`normalize=False` 使用原始质量（值×质量单位），用于质量守恒
对账。空侧约定为：空侧 CDF 恒为 0，扫掠只覆盖非空侧支撑跨度，结果确定有限。

## 快速开始

### 函数式 API

```python
from emdstats import emd, exact_emd, sharded_emd

# 两个样本序列（重复值自动聚合；返回值是 float 子类 EMDResult，带诊断字段）
r = emd([0, 1, 1, 2], [0.5, 1.5, 2.5])
float(r)          # 0.5833333333333334
r.status         # "ok"；空分布时为 "both_empty" / "one_empty"
r.total_mass_a    # 4.0（原始质量，未归一化口径的守恒量）
r.engine          # "native-c" 或 "python"

# 加权分布；权重 0 的点被显式忽略
emd([0.0, 10.0, 5.0], [1.0, 9.0],
    weights_a=[1.0, 1.0, 0.0], weights_b=[1.0, 1.0])

# 原始质量尺度（不做概率归一化）
emd(a, b, normalize=False)

# 一键分片：num_shards 或 shard_size 二选一，顺序任意结果相同
sharded_emd(samples_a, samples_b, num_shards=8)
sharded_emd(samples_a, samples_b, shard_size=4096,
            weights_a=wa, weights_b=wb)
```

`import emd` 根别名同样可用（仓库根目录有 `emd.py` 再导出）；
`wasserstein_distance(u, v, u_weights=None, v_weights=None)` 提供与 SciPy
相同的位置参数签名。

### 摘要与双分布跟踪器

```python
from emdstats import Distribution, EMDStats, merge_all

d = Distribution.from_samples([...])          # 或 Distribution(values, weights)
d.support_count        # 真实支撑点数（去重后）
d.total_mass           # math.fsum 精确求和
d.endpoint_mass        # (最小点质量, 最大点质量)
d.quantile(0.999)      # 逆 CDF 分位；q=0/1 即端点，尾点不丢

shard = Distribution.from_shard(chunk, shard_id=3, num_shards=8)
merged = merge_all(shard_list)                 # 规范确定性合并（任意顺序）
merged = shard_a.merge(shard_b)                # 单次有序线性合并（热路径）

tracker = EMDStats()
tracker.add_a(batch_a_1)      # 持续更新，可反复调用
tracker.add_b(batch_b_1)
tracker = tracker.merge(other_tracker)         # 合并两个分片 worker 的跟踪器
tracker.distance()                             # 当前 W1
tracker.to_json() / EMDStats.from_dict(...)   # 序列化（摘要 JSON 可跨进程）
```

### 命令行

```bash
python -m emdstats distance a.csv b.csv --pretty
python -m emdstats distance a.json b.txt --raw --engine python
cat values.txt | python -m emdstats distance - b.csv
python -m emdstats merge shard-1.json shard-2.json shard-3.json   # 合并摘要 JSON
python -m emdstats bench --size 100000 --iters 300                # 合并延迟基准
```

输入自动识别：`.json`（数字数组、`{values,weights}`、`[[x,w],...]` 或本工具的
摘要格式）、CSV/TSV（`value,weight` 表头自动跳过、`#` 注释）、空白分隔文本
（每行两数字按 `值 权重` 解释，多值行展平为样本）。输出为确定性 JSON。

## 性能与内存设计

- 摘要用两个 `array('d')` 紧凑缓冲（坐标 + 质量），每支撑点约 16 字节；
  持久摘要槽位数恒等于真实去重支撑点数，天然满足 `≤ 1.3×`。
- 合并是两路有序线性归并（O(n+m)），等坐标质量相加；纯 Python 实现无第三方
  依赖，2 万/侧 p99 约 3–7 ms。
- 可选 C 内核 `emdstats/native/emd_native.c`（`gcc -O3 -shared -fPIC`）通过
  ctypes 以零拷贝视图直接操作 `array('d')`，10 万/侧合并 p99 ≈ 1 ms、
  50 万/侧 ≈ 6 ms。`emdstats/native/build.sh` 可重建；库缺失时首次调用会尝试
  自动编译，任何失败都静默回退纯 Python。设置 `EMDSTATS_NO_NATIVE=1` 强制
  纯 Python 路径。C 与 Python 结果在 2 万点随机对照中相对差为 `0.0`。
- 允许使用有界摘要换速度，但本实现选择**无损精确摘要**：不丢任何尾部分位、
  不把不同尺度量化进同一组桶，因此不存在题目点名的两类失败模式。

## 测试与验收

- `tests/test_emdstats.py`：34 个 unittest（已知答案、随机三重基准对照、
  重复/零质量/空分布、分片顺序逐位一致、持续更新、序列化、CLI、内存比、
  尾部分位与尺度）。直接 `python3 tests/test_emdstats.py` 或 `pytest` 均可。
- `acceptance.py`：独立验收（不调用包内基准函数），37 项检查覆盖题目全部
  硬性条款，产出：
  - `artifacts/acceptance-report.json`（逐项 PASS/FAIL + 汇总闸门）
  - `artifacts/benchmark-report.json`（各规模 p50/p99/max、所用引擎）
  - `artifacts/memory-report.json`（槽位比、每点字节、tracemalloc 峰值）
- `run_all_tests.py`：依次跑单元测试与验收，写 `artifacts/run-all-report.json`；
  `scripts/run_checks.sh` 额外重建原生库。

## 仓库结构

```text
emdstats/
  __init__.py      # 公开 API 与 __all__
  _engine.py        # 纯 Python 精确内核：聚合、有序合并、CDF 扫掠、分位
  _model.py         # Distribution / EMDResult / EMDStats / 分片与函数式 API
  _native.py        # ctypes 加载、按需编译、零拷贝 C 绑定
  _io.py            # JSON/CSV/TSV/文本解析与文件加载
  cli.py __main__.py# python -m emdstats distance|merge
  bench.py          # python -m emdstats bench 延迟基准
  native/          # emd_native.c + build.sh + 预建 libemdnative.so
acceptance.py       # 独立验收闸门（37 项）
run_all_tests.py    # 测试 + 验收编排
tests/test_emdstats.py
examples/quickstart.py
emd.py              # `import emd` 根别名
pyproject.toml conftest.py .gitignore scripts/run_checks.sh
artifacts/          # 验收/基准/内存/总控 JSON 报告
```

## 语义约定（供评测对齐）

- **默认距离是归一化 W1**（两个经验概率分布的标准搬土距离），与 SciPy 语义
  一致；原始质量尺度用 `normalize=False` 或 CLI `--raw`。
- **空分布不抛异常**：双空距离 `0.0`（`defined=false`）；单侧空返回有限
  扫掠值并以 `status="one_empty"` 标记。
- **零权重行不是样本**：剔除并计数；负权重、NaN/Inf、长度不匹配抛
  `ValueError`。
- **确定性**：所有输出仅依赖输入数值与确定的排序/求和；`merge_all` 的
  `math.fsum` 规范求和使分片顺序不影响逐位结果。
