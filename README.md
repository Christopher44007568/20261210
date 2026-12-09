# contingency-merge-test

零第三方 Rust 依赖的可合并列联表检验器。它从空目录开始构建，面向乱序分片、空组、稀疏类别和巨大计数；只保存真实出现的 `(行类别, 列类别)` 计数对，同时保留显式声明的零边际类别。

主检验是无连续性修正的 Pearson 卡方独立性检验。计数和边际使用 `u128` 精确累加，最终统计量用确定性顺序的 Kahan 求和；p 值通过正则化上不完全伽马函数高精度计算，不截断低计数，也不使用查表或正态近似代替尾概率。

## 验收结果

一键入口会执行格式检查、9 个 Rust 测试、4 个 Python 参考单元测试、Clippy `-D warnings`、release 构建、16 项 Python 独立验收和 1000 万条性能闸门：

```bash
python3 run_all_tests.py
# 或
bash scripts/run_checks.sh
```

当前本机证据：

- `python3 acceptance.py`：16 项检查全部通过，p 值与直接整批参考的最大绝对误差为 `1.11e-16`，远小于 `1e-10` 闸门；`python3 -m unittest discover -s tests` 的 4 个参考测试也全部通过。
- `cargo test --all-targets`：6 个库/性质测试和 3 个 CLI 端到端测试通过。
- `cargo clippy --all-targets -- -D warnings`：通过。
- 最终一键报告中的默认性能负载为 `10,000,000` 条、`512 × 512` 类别空间：中位吞吐 `7,921,848 updates/s`，三轮区间 `6,876,935–8,809,290 updates/s`；当时同机还有多个并行编码任务。实际非零类别对 `262,144`，峰值 RSS 约 `19 MB`，报告见 `artifacts/benchmark-report.json`。
- 高基数稀疏负载 `5,000,000` 条、`2048 × 2048` 类别空间：中位吞吐约 `5,027,526 updates/s`，实际非零类别对 `2,920,146`，峰值 RSS 约 `273 MB`，报告见 `artifacts/benchmark-high-cardinality.json`。

性能计时包含确定性键生成、字符串类别键处理和 `ContingencyTable::add`，不包含最终 JSON 报告结算。

## 统计口径

设单元格计数为 `n_ij`，行边际 `r_i = Σ_j n_ij`，列边际 `c_j = Σ_i n_ij`，总量 `N`，期望计数 `E_ij = r_i c_j / N`。

实现没有遍历完整 `R × C` 稠密矩阵，而是把缺失的零计数单元聚合进同一个 Pearson 统计量：

```text
X² = Σ_{实际非零单元格 k} (N n_k - r_i c_j)² / (N r_i c_j)
     + (N² - Σ_{实际非零单元格 k} r_i c_j) / N
```

第二项正好是所有未出现的活跃 `(行,列)` 组合的期望计数之和，因此结果与完整整批表的 Pearson 公式一致。整数乘积可放入 `u128` 时，差值先按精确整数计算，避免大总量下 `N n - r c` 抵消出假统计量；超大溢出场景才回退到正项紧凑公式。

p 值使用：

```text
p = Q(df / 2, X² / 2)
```

其中 `Q` 为正则化上不完全伽马函数。Rust 端使用 glibc `lgamma` 和 Numerical Recipes 级数/连分数；Python 独立参考使用 `math.lgamma` 和直接遍历所有活跃单元的公式。`df = (活跃行数 - 1) × (活跃列数 - 1)`。

显式声明但计数为零的行/列仍会出现在：

- `row_categories` / `column_categories`
- `row_margins` / `column_margins`
- `empty_row_categories` / `empty_column_categories`
- `cell_count = R × C`

它们不会从报告中消失。有效自由度只使用正边际维度，因为零边际类别没有观测信息，且其期望计数为零。

### 确定状态

| 状态 | 条件 | `df` | `chi2` | `p_value` | 结论字段 |
| --- | --- | ---: | ---: | ---: | --- |
| `empty` | `N = 0`，包括只有声明类别或全零宽表 | 0 | 0 | 1 | `empty_table_not_tested` |
| `single_category` | 至少有数据，但活跃行和活跃列都只有 1 个 | 0 | 0 | 1 | `single_category_not_tested` |
| `degenerate_dimension` | 只有 1 个活跃行或只有 1 个活跃列 | 0 | 0 | 1 | `degenerate_dimension_not_tested` |
| `ok` | 至少 2 个活跃行和 2 个活跃列 | 正整数 | Pearson 统计量 | 高精度尾概率 | `reject_independence` / `do_not_reject_independence` |

默认 `alpha = 0.05`，当 `p <= alpha` 时 `significant=true` 且拒绝独立性。报告还附加 `yates_2x2`（仅活跃 `2 × 2` 表）和 `likelihood_ratio` G 检验作为交叉信息；主结论始终使用上面的无修正 Pearson 口径。

## 快速使用

```bash
cargo run --release --bin contingency-test -- shard-1.csv shard-2.csv shard-3.csv

printf 'g1,c1\n g1,c2\n g2,c1\n g2,c2\n' | \
  cargo run --release --bin contingency-test

cargo run --release --example quickstart
```

每个文件视为一个分片，按命令行顺序合并。合并满足加法交换律和结合律；文件顺序、分片切点和逆序输入不会改变计数、边际或数值结论。重复运行同一命令也会得到相同规范 JSON。

保留空组：

```bash
contingency-test \
  --declare-row empty_group \
  --declare-column unused_category \
  shard-a.csv shard-b.csv
```

常用参数：

- `--alpha 0.01`：设置显著性水平。
- `--order lexicographic|numeric|natural`：规范类别排序，默认字典序。
- `--format auto|long|wide|jsonl|table-json`：输入格式。
- `--header auto|always|never`：长表表头处理。
- `--output report.json`：把 JSON 报告写入文件。
- `-h, --help`：完整帮助。

## 输入格式

长表 CSV/TSV，每行一条观测；第三列可选为整数计数：

```csv
row,column,count
group_a,rare,1
group_a,common,120
group_b,common,180
```

两列时每行计为 1。支持引号包裹的含分隔符类别、`#` 注释、空行和常见表头名（`row/group/x`、`column/category/y`、`count/freq/weight`）。

宽表第一行为列类别，后续每行是一个行组及其各列计数；全零行可明确表示空组：

```csv
group,rare,common
empty_group,0,0
group_a,1,120
group_b,4,180
```

也支持 JSONL 对象/数组和表 JSON：

```json
{"row":"group_a","column":"rare","count":1}
["group_a","common",120]
{"rows":["a","b"],"columns":["x","y"],"cells":[{"row":"a","column":"x","count":10}]}
```

## 输出字段

```json
{
  "status": "ok",
  "test": "pearson_chi_square_independence",
  "conclusion": "do_not_reject_independence",
  "alpha": 0.05,
  "chi2": 0.7936507936507936,
  "p_value": 0.3729984836134871,
  "df": 1,
  "critical_value": 3.841458820694128,
  "significant": false,
  "total": 100,
  "row_categories": ["r1", "r2"],
  "column_categories": ["c1", "c2"],
  "row_margins": [30, 70],
  "column_margins": [40, 60],
  "cell_count": 4,
  "nonzero_cell_count": 4,
  "empty_row_categories": [],
  "empty_column_categories": [],
  "cells": [
    {"row": "r1", "column": "c1", "count": 10, "expected": 12.0}
  ],
  "additional_tests": {
    "yates_2x2": {"statistic": 0.44642857142857145, "p_value": 0.5040358664525046, "df": 1},
    "likelihood_ratio": {"statistic": 0.8043486460964835, "p_value": 0.36979636792989634, "df": 1}
  }
}
```

`cells` 只列非零实际类别对；完整类别和零边际通过类别数组、边际数组和空类别数组保留。

## 库 API

```rust
use contingency_merge_test::{evaluate, ContingencyTable, CategoryOrder, render_report};

let mut table = ContingencyTable::new();
table.declare_row("empty_group");
table.add_count("group_a", "rare", 3)?;
table.add("group_a", "common")?;

let mut other = ContingencyTable::new();
other.add_count("group_b", "common", 9)?;
table.merge(&other)?;

let outcome = evaluate(&table, 0.05)?;
let report = render_report(&table, &outcome, CategoryOrder::Lexicographic);
println!("{report}");
```

`merge` 只合并稀疏计数和已声明类别；`evaluate` 不修改表，因此可以重复结算。

## 工程结构

- `src/table.rs`：稀疏表、`u128` 计数、类别声明、分片合并、规范排序。
- `src/stats.rs`：Pearson 统计量、精确差值路径、Kahan 求和、伽马尾、临界值、Yates/G 检验和状态判定。
- `src/report.rs`：确定性 JSON 报告。
- `src/io.rs`：流式 CSV/TSV、宽表、JSONL 和表 JSON 加载。
- `src/json_lite.rs`：零依赖最小 JSON 解析器。
- `src/hash.rs`：快速确定性哈希。
- `src/main.rs`：`contingency-test` CLI。
- `src/bin/bench_throughput.rs`：吞吐和 RSS 基准。
- `tests/parity.rs`、`tests/cli.rs`：Rust 性质、边界、合并和 CLI 测试。
- `tests/test_reference.py`：Python 高精度参考的独立单元测试。
- `acceptance.py`：标准库独立高精度交叉验收。
- `run_all_tests.py`、`scripts/run_checks.sh`：一键检查。
- `artifacts/`：验收、基准和全检报告。

## 复现基准

```bash
cargo build --release --bin bench_throughput
./target/release/bench_throughput \
  --updates 10000000 --distinct-rows 512 --distinct-columns 512 \
  --rounds 3 --seed 20261210 --workload mixed \
  --json artifacts/benchmark-report.json
```

不安装 Python 第三方依赖；Rust crate 也没有外部依赖。
