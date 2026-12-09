# paircorr · 成对缺失相关矩阵统计器

从零交付的**成对删除（pairwise deletion）Pearson 相关矩阵**统计器：流式增量更新、多 worker 分片合并、任意缺失模式、尺度/量级变化、顺序无关、零方差显式状态。核心为零第三方运行时依赖的 Python 包（标准库）+ 随仓库提供并可源码重建的 C++17/`long double` 加速内核（`ctypes` 加载，失败时自动回退到数值等价的纯 Python Welford 内核）。

当前容器（Ubuntu 24.04 / Python 3.12.3 / AMD Ryzen 7 9700X，16 逻辑核）实测：

- V=8 稠密行的公开 `update(row)` 热路径中位 **≈ 55.5 万行/秒**（验收 10 万行×3 轮）/ **55.9 万行/秒**（基准 20 万行×5 轮中位，合同闸门 20 万/秒，余量 2.8×）；30% 缺失（走规则归一化慢路径）仍 ≈ 38 万行/秒。V=16 稠密 ≈ 33.6 万行/秒。
- 原生内核与 60 位 Decimal 独立 oracle 在 5 组随机/对抗数据集上**每个有效对的相关系数最大误差为 0.0**（双精度输出逐位相同）；纯 Python 内核最大绝对误差 ≤ 2.8e-15。
- 每个变量对只保存 1 条固定长度充分统计量记录：记录数 `P = V(V-1)/2 ≤ 0.5 V²`（V=256 时比值 0.496），远低于 `1.2 V²` 预算；紧凑载荷 `48P + 24V + 18` 字节，V=200 时仅 ≈ 0.96 MB，且状态大小与已处理行数无关。
- `python3 acceptance.py`：**12/12 闸门通过**；`python3 run_all_tests.py`：**63/63 测试通过**。报告见 `artifacts/acceptance_report.json`、`artifacts/benchmark_report.json`。

## 一键验证

```bash
# 重建原生库 + 63 个 unittest + 12 项端到端验收 + 性能/内存闸门（约 30 秒）
bash scripts/run_checks.sh

# 或分步：
make native            # 用 g++ 重建 paircorr/native/libpaircorr.so
python3 run_all_tests.py          # 单元测试
python3 -u acceptance.py         # 硬闸门，写 artifacts/acceptance_report.json
python3 -m paircorr.benchmark --check   # 吞吐/内存基准，写 artifacts/benchmark_report.json
python3 examples/demo.py          # 带缺失样例的端到端演示
```

也提供本批任务常见的根目录包装入口：`./run_tests.sh`（等价 `run_all_tests.py`）与 `./run_acceptance.sh`（先确保原生库存在再跑 `acceptance.py`）。

仅需 Python ≥ 3.10 标准库；C++ 内核可选（仓库已带 x86_64 Linux 预编译 `.so`，只依赖 libc/libm/libgcc）。无 numpy/pandas/pytest 也可运行全部验收。

## 需求对照

| 题目硬要求 | 实现位置 | 验证证据 |
| --- | --- | --- |
| 成对缺失的相关矩阵，成对删除规则一致 | `paircorr/core.py` 的 `CorrelationAccumulator.update`；C++ `pc_update_row` 只对两端都有限的格子更新 | `acceptance.py::check_pairwise_rule_no_zero_fill`：手工构造“填零会得到 r=0.405”的数据，本实现严格为 n=6、r=1.0；CSV 空字段/`NA`/`NaN`/`null`/哨兵 `-999` 同规则 |
| 每对有效样本数正确（总体矩阵正常但单对 n 错仍判失败） | 每对独立 `n` 计数（`PairState.n` / `_PyPair.n`），报表 `counts` 对称矩阵；对角为各变量观测数 | 验收与 `tests/test_numerical_reference.py` 对**每个对**逐一比对 Decimal oracle 的 `n`（精确相等），任何单对计数错误即闸门失败；缺失块/稀疏/MCAR 五数据集全覆盖 |
| 相关系数与高精度参考相对误差 ≤ 1e-8 | 80 位 `long double` Welford 在线矩 + 输出裁剪；独立 60 位 `Decimal(float)` oracle | 5 组数据集（V=3..10、N=240..1500、MCAR/分块/55% 稀疏/尺度 regime）原生最大绝对误差 0.0；判据 `|got-ref| ≤ 1e-8·max(|ref|,1e-10)` 全部通过，`|r|≥1e-6` 的严格相对误差 ≤ 1e-12 |
| 合并结果相对误差 ≤ 1e-8 | 并行 Welford 合并公式（均值 + 离差 between 项），C++ `pc_merge` 长双精度；快照为规范二进制 | 6 种分片方案 × 正/逆序 × 字节往返共 24 组合并对单趟最大差 ≤ 5.6e-17；合并结果再对 Decimal oracle 闸门通过 |
| 多 worker 分片 | `paircorr/workers.py`：`ProcessPoolExecutor`（fork），每 worker 独立累加并返回快照，父进程按分片 id 规范序合并 | `check_multiprocess_workers`：workers=1/2/4 × shards=1/4/8/16 结果与单进程逐对一致（差 ≤ 2.8e-17，n 全相等）；`tests/test_workers.py` 含真实进程池与字典行 |
| 不同缺失模式 | `None`/`NaN`/±Inf/文本 token/数值哨兵；序列行、字典行、CSV/TSV/JSON/JSONL | `tests/test_core_basics.py`、`tests/test_io_cli.py`、验收 `decimal_oracle_accuracy`（MCAR、连续块缺失、半稀疏、token、哨兵） |
| 尺度变化 | 直接累积原始量纲矩，Pearson 对任意非零仿射变换不变；跨尺度 regime 的分段分片可正确合并 | `check_scale_changes`：`1e9·x+1e12`、`1e-6·x`、`100·x+3e8` 等变换后对自身 Decimal 误差 ≤ 6.5e-14；三段 `1e12 / 1e6 / 1` 尺度 regime 合并对 oracle 误差 0.0；负尺度按数学正确翻转符号 |
| 增量更新 | 每行/每对/每批均可流式 `update`，任意时刻 `report()` 快照；不保留原始行 | `test_incremental_matches_batch`：逐行更新与 `update_batch` 报表字典完全相等；状态大小与 N 无关 |
| 变量顺序不改变输出 | 内部按声明顺序的规范三角槽位 `(i,j)`；结果按变量名对齐 | `check_order_invariance`：V=4 的**全部 24 种列排列**按变量名逐对相等；10 种行洗牌 + 逆序最大差 0.0（原生）/≤1e-12 |
| 到达顺序不改变输出 | Welford 加法/合并满足交换结合（浮点舍入级差异）；worker 结果按 shard id 排序合并 | 行洗牌/逆序、分片正序/逆序、完成顺序无关的进程池测试 |
| 零方差对明确状态 | 每对返回稳定状态码字符串 + `correlation=null`（JSON 严格 `allow_nan=False`） | `check_zero_variance_statuses` 与 `tests/test_statuses.py`：`insufficient_samples`（n<2）、`zero_variance_x`、`zero_variance_y`、`zero_variance_both`、对角线常量共 6 类场景 + JSON 无 NaN |
| 更新吞吐 ≥ 20 万次/秒 | 单次 ctypes 调用进入 C++ 热循环，`long double` Welford；稠密数值行走 ctypes 整列直构快速路径，缺失/哨兵走规则归一化；另有批量与 `update_pair` 原语 | `check_throughput`：V=8 稠密 10 万行×3 轮中位 ≈ 55.5 万行/s（余量 2.78×）；基准 20 万行×5 轮中位 ≈ 55.9 万行/s；V=16 ≈ 33.6 万行/s；`update_pair` 原语 ≈ 121 万次/s；批量 V=16 ≈ 30.6 万行/s（报告 `artifacts/benchmark_report.json`） |
| 状态内存 ≤ 变量数² 的 1.2 倍 | 每无序对一条定长记录（计数 + 5 矩），无历史缓存、无 Python 每对对象（原生态在 `.so` 内） | `check_memory`：V=2..256 记录比 `P/V² ≤ 0.498 ≤ 1.2`；紧凑状态字节随 V 翻倍 ≈ 4×（3.97..4.00）；V=200 子进程实测 VmRSS ≈ 25 MB、状态载荷 ≈ 0.96 MB |
| 不把缺失填零、成对删除规则一致 | 缺失格编码为 NaN，C++ 以 `isfinite` 判定；Python/原生/合并/worker/CLI 全部走同一规则 | 代码审查 + `check_pairwise_rule_no_zero_fill` 反例 + 双后端逐对 parity 测试 |

## 数学定义

对变量对 `(i, j)`，设 `S_ij` 为两行坐标都观测到的行集合，`n_ij = |S_ij|`。每对维护并行 Welford 充分统计量：

```text
n, mean_x, mean_y
sxx = Σ (x - mean_x)^2
syy = Σ (y - mean_y)^2
sxy = Σ (x - mean_x)(y - mean_y)

r_ij = sxy / sqrt(sxx · syy)        # 状态 ok 时
```

Welford 递推以当前均值为中心，避免 `Σx²` 类原始矩在大均值/小方差下的灾难性抵消；C++ 内核使用 80 位 `long double` 累加，输出转 `float64` 并裁剪到 `[-1,1]`。

分片合并使用并行 Welford 组合（A、B 两个摘要）：

```text
n  = nA + nB
mx = mxA + (mxB - mxA) · nB/n
my = myA + (myB - myA) · nB/n
sxx = sxxA + sxxB + (mxB-mxA)^2 · nA·nB/n
syy = syyA + syyB + (myB-myA)^2 · nA·nB/n
sxy = sxyA + sxyB + (mxB-mxA)(myB-myA) · nA·nB/n
```

因此任意切分/到达顺序的合并结果与单趟累积在浮点舍入范围内一致；计数为精确整数加法。

## 状态码契约

| `status` | 含义 | `correlation` |
| --- | --- | --- |
| `ok` | `n ≥ 2` 且两变量在该成对样本上方差均为正 | `[-1, 1]` 浮点 |
| `insufficient_samples` | 有效配对数 `< 2`（含空矩阵、全缺失、仅 1 对） | `null` |
| `zero_variance_x` | x 在 `S_ij` 上为常量（`sxx == 0`） | `null` |
| `zero_variance_y` | y 为常量 | `null` |
| `zero_variance_both` | 两者均为常量 | `null` |

状态是**按对**判定的：例如 x 在仅与 y 配对的子集上恒定、但在 y 缺失的行中变化，该对仍返回 `zero_variance_x`（见 `tests/test_statuses.py::test_constant_subset_defined_by_pairwise_missing`）。JSON 输出使用 `allow_nan=False`，未定义相关一律编码为 `null`，不会产生 `NaN`/`Infinity` 非法 JSON。

## Python API

```python
from paircorr import CorrelationAccumulator, run_shards, compute_correlation_matrix

# 声明变量顺序（顺序即输出矩阵的行列顺序；也可用默认 v0..vN）
acc = CorrelationAccumulator(["temperature", "humidity", "pressure"],
                             missing_values=[-999])  # 额外数值哨兵

# 流式：每行一个序列（位置对齐）或字典（按名对齐，缺键=缺失）
acc.update([21.3, 64.0, 1013.2])
acc.update({"temperature": 22.0, "humidity": None, "pressure": 1012.9})
acc.update_batch(many_rows)          # 批量热路径（原生内核一次调用）
acc.update_pair(0, 1, 21.3, 64.0)   # 最细粒度的成对观测原语

report = acc.report()                # 任意时刻快照
report.counts                        # V×V 有效样本数（对角=各变量观测数）
report.correlations                  # V×V，未定义为 None
report.statuses                      # V×V 状态字符串
report.pair("temperature", "humidity")   # PairResult(n, correlation, status, ...)
report.to_dict() / report.to_json()  # JSON 安全契约
report.correlation_matrix()          # 便于数值计算的 float 矩阵（未定义为 NaN）

# 分片合并：每个 worker 一个累加器，合并摘要
merged = CorrelationAccumulator(names)
for shard in shards:
    s = CorrelationAccumulator(names); s.update_batch(shard); merged.merge(s)

# 或直接多进程（按 shard id 规范序合并，与完成顺序无关）
report = run_shards(rows, names, workers=4, shard_count=8)

# 一次性便利函数
report = compute_correlation_matrix(rows, names)
```

快照可跨进程/磁盘传输：`blob = acc.to_bytes()`（规范二进制：`PCRR` 头 + 每对 `int64 n` 与 5 个 float64 矩 + 每变量摘要），`CorrelationAccumulator.from_bytes(blob, variables=names)` 还原；也可用 `PAIRCORR_BACKEND=python|native` 强制后端。

## 命令行

```bash
python3 -m paircorr.cli matrix examples/sample.csv --pretty
python3 -m paircorr.cli matrix data.jsonl --workers 4 --shards 16 --out report.json
python3 -m paircorr.cli matrix data.csv --missing -999 --missing -888 --backend native
cat data.csv | python3 -m paircorr.cli matrix - --pretty
```

支持 `.csv`/`.tsv`（首行表头，`--no-header` 关闭）、`.json`（行数组或 `{"variables": [...], "rows": [...]}`）、`.jsonl`（每行列表或字典）。空字段与 `NA/N/A/NaN/null/None/./?` 视为缺失；`--missing` 可重复声明数值哨兵。`--workers>1` 走真实进程池分片。输出即上面的 JSON 契约（`counts`/`correlations`/`statuses`/`variables`/`metadata`）。

## 项目结构

```text
paircorr/
  __init__.py        # 公开 API 导出
  core.py            # CorrelationAccumulator / Report / Welford Python 内核 / 合并 / 序列化
  native.py          # ctypes 绑定与后端自动探测
  native/paircorr_core.cpp   # C++17 内核：长双 Welford、并行合并、序列化、报表
  native/libpaircorr.so       # 预编译 x86_64 Linux 加速库（可 make native 重建）
  reference.py       # 60 位 Decimal 独立 oracle + math.fsum 参考 + 误差度量
  workers.py         # 多进程分片与规范序合并
  io.py              # CSV/TSV/JSON/JSONL 读取与缺失规则
  cli.py / __main__.py
  benchmark.py       # 吞吐/内存基准与硬闸门
tests/               # 63 个 unittest（数值 oracle、顺序、合并、进程、状态、IO/CLI、schema、内存）
acceptance.py        # 12 项端到端硬闸门 -> artifacts/acceptance_report.json
run_all_tests.py     # unittest 入口
benchmarks/bench.py  # 基准包装脚本
examples/            # sample.csv 与 demo.py
scripts/             # build_native.sh / run_checks.sh
Makefile / pyproject.toml / requirements.txt
artifacts/           # 验收与基准报告、日志
```

## 精度与性能说明

- 验收 oracle 直接对输入的每个 binary64 值取 `Decimal(float)` 并以 60 位精度计算 Pearson，因此参考值是“输入双精度数据的精确相关”；原生长双内核输出与之一致到同一 `float64`（实测最大误差 0），远严于 1e-8 合同。
- 吞吐测量的“一次更新”= 一次 `CorrelationAccumulator.update(row)`（一行 V 个变量的观测，缺失以 NaN/None 给出），包含 Python 单元格归一化、ctypes 调用与 C++ 成对循环；这是公开 API 的真实热路径，而非批量捷径。`update_batch` 与 `update_pair` 另测。
- 内存口径：状态是 **O(V²) 的定长记录**，不缓存任何原始行；基准中的进程峰值 RSS 主要来自生成的输入数据集与 Python 分配器保留，状态本身的字节数由 `state_bytes_compact()` / C 侧 `pc_state_bytes()` 精确给出并随报告落盘。
- 数值裁剪仅把理论上应在 `[-1,1]` 的结果限制到区间内；状态判定基于未裁剪的长双中心矩符号。

## 环境与重建

- 开发/验证环境：Ubuntu 24.04、Python 3.12.3、g++ 13.3.0（x86_64）。
- 无第三方运行时依赖；`pip install -e .` 也可安装并获得 `paircorr` 命令（打包元数据已含 `.so` 与源码）。
- 若预编译库不可用（其他架构/被删除），包自动使用纯 Python 内核，所有正确性/合并/状态契约不变；性能闸门在原生后端下满足。设置 `PAIRCORR_BACKEND=python` 可强制纯 Python，`PAIRCORR_BACKEND=native` 可强制原生（缺失即报错）。
