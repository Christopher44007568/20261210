# mhf · 精确多分片多重假设筛选器

零第三方依赖的 C++17 命令行筛选器，实现整批 Benjamini–Hochberg（BH / FDR）
step-up 检验。输入面向真实评测批次：大量微小 p 值、重复假设、缺失/非法值、
分片乱序与固定错误发现预算 `q`。筛选集合、阈值边界和每个假设的有效次序都与
独立的 Python `Fraction` 精确参考实现逐字段一致；重复输入不改变发现数，缺失值
显式隔离；1000 万行基准中位吞吐约 **5.29M 行/秒**（闸门 5M），峰值内存随去重后
假设数线性增长，与分片数无关。

当前环境：Ubuntu 24.04、g++ 13.3（`-std=c++17 -O3 -march=native -pthread`）、
Python 3.12（仅标准库，用于测试与独立 oracle）、AMD Ryzen 7 9700X（8 核 16 线程）、
7.2 GiB 内存。

## 一键验证

```bash
make build                 # 编译 build/mhf（零依赖，约 2 秒）
make test                  # 12 个 unittest（会驱动 CLI 做端到端比对）
python3 acceptance.py      # 138 项验收：oracle 对抗比对 + 边界 + 性能 + 内存
python3 run_all_tests.py   # 上面三步串行，写 artifacts/run-all-report.json
bash scripts/run_checks.sh # 等价于 python3 run_all_tests.py
make bench                 # 1000 万行、8 分片、7 次的内置基准（低于 5M 闸门退出码 3）
```

最近一次 `python3 run_all_tests.py`：build/unit-tests/acceptance 全部退出码 0，
`checks: 138/138 passed`、`overall_pass=True`，acceptance 阶段约 37 秒。报告在
`artifacts/acceptance_report.json`、`artifacts/benchmark_report.json`、
`artifacts/run-all-report.json`。

## 验收口径与证据

| 题目硬要求 | 实现方式 | 证据 |
| --- | --- | --- |
| 筛选集合/边界/次序与整批参考一致 | C++ 用十进制有理数精确比较；Python `Fraction` oracle 独立实现同一 BH | 15 万随机+对抗批次在 4 种分片顺序/线程组合下，m、k、成员集合、逐 id 秩、midrank、边界 p 与临界分数全部相等；138/138 检查通过 |
| 大量微小 p 值 | 精确保留十进制指数（`1e-300`、`5e-324` 等不经过 float 排序决策），大整数交叉相乘 | `tests/test_mhf.py::test_tiny_values_exact_order`；对抗集含 12% 指数 1–300 的微 p |
| 重复输入不改变发现数 | 按假设 id 开放寻址去重，重复投递只计 `duplicate_rows_removed`；同 id 冲突 p 取最小 | 全量重复两遍（2× amplification）后 m/k/集合不变；单测 `test_duplicate_amplification_does_not_change_set` |
| 缺失值显式隔离 | 空串/`NA`/`N/A`/`null`/`none`/`NaN`/`inf`/越界/不可解析全部进 `quarantine.csv` 与 JSON `quarantine`，带 shard/line/id/raw/reason，不进入 m | 对抗集 1400 个脏行的隔离多重集与 oracle 完全一致；示例隔离 7 行 |
| 分片乱序、到达顺序无关 | 每个文件是独立分片；结果只依赖合并后的多重集与 `(p,id)` 规范序；合并按分片序号确定性进行 | 正序/逆序/随机排列、`--threads 1/8/16` 的结果与指纹一致 |
| 每秒至少 500 万条 | 分片并行解析 + 紧凑精确数 + 基数排序 + 精确 BH 扫描 | `mhf bench` 1000 万行 7 次中位 **5.29M/s**（速率序列 5.18–5.51M），闸门 5.0M；低负载分段计时约 5.9–6.0M/s |
| 资源只随未决假设数增长 | 哈希表/记录/排序数组均为 O(m)；工作线程数有界；不保留按分片数或重复行数的平方状态 | RSS：1M 行约 267 MB、4M 行约 1045 MB，4 倍数据峰值比 3.92；1M 行 1/4/8 分片 RSS 均约 266–267 MB |
| 等所有分片到齐后一次发布 | 纯批处理 CLI：读入全部文件→合并→计算→一次性写结果；`summary.json` 走临时文件+原子 rename；没有“宽松初稿再改写”的路径 | 代码路径只有一次最终结果构造；输出文件在计算完成后写出 |
| 不四舍五入掩盖边界差异 | 边界判定用 `Dp·m·10^a ≤ Dq·i·10^b` 的大整数精确比较；double 仅作带 1e-12 保守裕度的快筛，裕度内一律回退精确路径 | 手工构造 `0.025` 与 `0.025000000000000001` 等贴边用例，CLI 与 oracle 对“等号纳入/近旁排除”判定一致 |

## 数学定义

设去重并隔离缺失后共有 `m` 个有效假设，其精确 p 值升序为
`p_(1) ≤ p_(2) ≤ … ≤ p_(m)`，固定 FDR 预算为十进制小数 `q`（默认 `0.05`）。
BH step-up 取

```text
k = max { i ∈ 1..m : p_(i) ≤ q · i / m }，若集合为空则 k = 0
```

发现集合为规范序的前 `k` 个假设。比较全部按原始十进制文本精确进行：若
`p = Dp·10^ep`、`q = Dq·10^eq`，则

```text
p_(i) ≤ q·i/m  ⇔  Dp·m·10^(ep−e) ≤ Dq·i·10^(eq−e)，e = min(ep, eq)
```

两端用无符号大整数（`src/bigint.hpp`）比较，不做任何浮点舍入。

并列语义：排序键为 `(精确 p, id 字典序)`，每个假设输出规范 `rank` 与并列组
`midrank`。由于阈值 `q·i/m` 随秩递增，最大满足下标 `k` 不可能切在同一个 p
并列组中间（若 `p_(k)=p_(k+1)` 且第 k 行满足，则第 k+1 行也满足，与 k 最大矛盾），
因此并列组的纳入与 id 次序无关。

去重语义：以假设 id 为唯一键。同一 id 的重复投递（跨分片或片内）只计一次；
若同一 id 出现不同的精确 p（正常数据不会），按与顺序无关的规则保留最小 p 并计
`duplicate_id_conflicts`。缺失/非有限/越界/不可解析行不参与去重和 `m`，全部隔离。

## 精确性与性能设计

- `src/decimal.hpp`：十进制 token 的精确解析与无分配三向比较、规范科学计数/ plain
  十进制渲染。
- `src/cnum.hpp`：热路径紧凑精确数 `CNum`——≤19 位有效数字用 `uint64 尾数 +
  int32 指数` 表示（覆盖 `%.17g` 往返文本），超长数字自动回退到精确数字串；
  排序比较是纯整数运算。
- `src/bigint.hpp`：最小大整数与 `10^k` 表，只用于 BH 边界的精确交叉相乘和临界
  分数渲染。
- `src/json_min.hpp`：零依赖 JSON 解析，数字保留原始文本。
- `src/engine.hpp`：输入切分、列名别名归一化、开放寻址去重表、保守 double 快筛
  + 精确回退、LSD 基数排序（按 binary64 保序位粗排，等键桶内用精确比较精炼，
  最终次序仍是精确十进制序）、并列组与指纹。
- `src/pipeline.hpp`：分片并行解析（有界线程池，默认硬件并发，可用 `--threads`
  控制）→ 确定性串行全局去重合并（按分片序号）→ 基数排序 → 精确 BH → 输出。
  线程调度不影响结果：分片相互独立，合并顺序固定，最终排序是全局规范序。
- `src/main.cpp`：`filter` 与 `bench` 子命令、CSV/JSON 输出与原子发布。

double 快筛的安全性：screen 用 double 计算 `p ≈ q·i/m`，仅当两侧相对差大于
`1e-12`（比 double 误差高约三个数量级）时采用浮点结论；裕度内的秩一律走大整数
精确判定。验收中的 15 万随机批次与贴边构造会覆盖快筛路径，任何误判都会表现为
与 oracle 的成员/秩不一致。

## 命令行用法

```bash
# 每个文件是一个分片，按命令行顺序合并（结果与顺序无关）
./build/mhf filter -q 0.05 --out-dir artifacts/demo \
    examples/shards/shard_a.csv examples/shards/shard_b.csv examples/shards/shard_c.csv

# 整个目录都是分片；或从标准输入读单流
./build/mhf filter --shards-dir /path/to/shards -q 0.01
cat batch.csv | ./build/mhf filter -q 0.05

# 控制并行度与输出
./build/mhf filter --threads 8 --id-column hypothesis_id --p-column p_value \
    --format csv --summary result.json shard-*.csv

# 内置性能基准（内存中生成确定性数据，不计文件 IO 与指纹）
./build/mhf bench --rows 10000000 --shards 8 --repeats 7
```

选项：`-q/--q/--fdr/--alpha/--budget`（十进制预算，默认 `0.05`）、
`--id-column`、`--p-column`（默认自动识别）、`--format auto|csv|tsv|jsonl|json`、
`--shards-dir`、`--out-dir`（同时写四个产物）、`--summary`、
`--discoveries-csv`、`--ranks-csv`、`--quarantine-csv`、`--no-records`
（JSON 不带逐记录数组）、`--threads N`、`-h/--help`、`-V/--version`。

支持的输入：

- CSV/TSV：首行表头可选；列名大小写/分隔符不敏感，识别 `id/hypothesis_id/hid/uid/
  name/key/feature/gene/...` 与 `p/p_value/pvalue/pval/...`。无表头时按
  `id,p` 两列位置约定，单列视为纯 p 值流。`#` 注释行与空行跳过。
- JSONL：每行一个对象（键名同样归一化匹配）或数组 `[id,p]`/`[p]`。
- JSON：对象数组，或含 `rows/data/records/shards/items` 数组的对象；数字保留原文。
- 缺失标记：空串、`NA/N/A/N.A./null/none/nil/missing/unknown/?/.`；
  非有限：`NaN/Inf/Infinity`（含正负号）；`[0,1]` 外与不可解析 token 分别隔离。

`--out-dir` 产物：

- `summary.json`：计数、`m/k`、`boundary`（`rank`、`p_exact`、`p_scientific`、
  `critical_fraction`=未约分精确分数）、`fingerprint` 与耗时；默认还含
  `discoveries` 与 `quarantine` 数组。
- `discoveries.csv`：`rank,midrank,id,p_exact,p_scientific,discovered`（仅发现行）。
- `ranks.csv`：全部有效假设的规范次序与 `discovered` 标记（逐假设有效次序）。
- `quarantine.csv`：`shard,line,id,raw,reason`（显式隔离台账）。

退出码：`0` 成功；`2` 用法/参数错误；`1` 输入不可读、表头缺列或 q 非法等运行错误；
`mhf bench` 在中位吞吐低于 5M 闸门时返回 `3`。

## Python 精确参考 API

`mhf_reference.py` 仅用标准库，既是验收 oracle，也可直接作为库调用：

```python
from mhf_reference import load_batch, reference_filter

result = load_batch(["shard_0.csv", "shard_1.csv"], q_text="0.05")
print(result["m"], result["k"], result["discoveries"])
print(result["boundary"]["p"], result["boundary"]["critical"])  # fractions.Fraction
print(result["rank_of"]["H00000001"])
```

`examples/make_example.py` 重新生成 `examples/shards/` 与 `examples/expected.json`
（`m=18、k=13`，含跨分片重复 H002、`5e-324`、贴边 `0.025000000000000001` 与 7 行
隔离）；在示例目录上运行 CLI 并与 `expected.json` 比对可复现文档中的结果。

## 目录结构

```text
src/decimal.hpp   精确十进制解析/比较/渲染
src/cnum.hpp      紧凑精确数热路径
src/bigint.hpp    边界交叉相乘大整数
src/json_min.hpp  最小 JSON 解析（保留数字原文）
src/engine.hpp    解析、去重表、基数排序、BH、输出数据结构
src/pipeline.hpp  并行分片管线与确定性合并
src/main.cpp      CLI（filter / bench）
tests/test_mhf.py 12 个 unittest（oracle 手工用例 + CLI 端到端）
acceptance.py     138 项独立验收与性能/内存闸门
run_all_tests.py  一键编排并写 artifacts/run-all-report.json
scripts/run_checks.sh
mhf_reference.py  Python Fraction 精确 oracle / 库
examples/         可复现小批次与 expected.json
artifacts/        验收/基准/全量报告（JSON）
Makefile
```

## 复现与稳定性说明

- 对抗数据由 `acceptance.py` 以固定种子 `20261210` 生成（15 万唯一 id、微 p、
  贴边值、3.8 万重复拷贝、1400 脏行、7 分片、随机洗牌），每次运行结果可复现。
- 性能数字来自同一台机器的 `mhf bench`（内存中确定性数据，不含磁盘 IO 与指纹）；
  共享机器上单次速率有几个百分点波动，因此闸门取 7 次速率的中位数，阈值固定为
  5,000,000 行/秒。验收报告保存全部单次速率。
- 内存数字来自 `/proc/<pid>/status` 的 `VmHWM` 高水位；1M→4M 行峰值比 3.92，
  符合 O(m)。
- 本项目不依赖任何第三方库或网络；C++ 只使用标准库与 pthread。
