# rank-correlation

零第三方依赖的 Rust Spearman 秩相关统计器，面向全新工程中的流式更新、任意分片合并、重复并列和严格单调变换场景。

核心实现使用平均秩（midrank）和并列校正，不做截排名、尾部忽略或缺失中心化。摘要只保存稀疏频次，最终结果与完整排序后的平均秩 Pearson 相关对齐。

## 验收口径

- **精确并列**：相同值共享平均秩，并输出 `tie_correction_x/y = Σ(t³−t)/12`。
- **任意分片合并**：每个分片是独立 `RankSummary`，通过频次相加合并；连续切块、轮询切块、单条分片、逆序和随机顺序均得到同一结果。
- **精度**：整数缩放秩矩在 `i128` 中累加，最终仅做一次 `f64` 开方；独立 Python 参考验收阈值为 `1e-10`，当前报告最大误差为 `0.0`。
- **单调变换不变**：仿射、立方和混合严格递增变换后，相关系数、精确秩矩和有效数量逐字段一致。
- **常量序列**：空样本、单样本、`x` 常量、`y` 常量和双常量都返回有限 JSON；统计上未定义的 `rho` 输出为 `0.0`，同时 `rho_defined=false` 并给出确定的 `status`。
- **缺失值**：`null`、空字段、`NA` 等计入 `missing_count`；`NaN` 计入 `invalid_count`；只有两个坐标都有效时才进入 `valid_count`。
- **吞吐与内存**：热路径每次更新只写一个稀疏 `(x,y) -> count` 表；重复更新不会增加不同键数量。发布基准中位吞吐约 `10.98M updates/s`，高于 `5M/s` 闸门。

## 数学定义

设有效配对数为 `n`。对某一坐标的一个并列组，组大小为 `t`，组前有 `L` 个更小观测，则其平均秩为：

```text
R = L + (t + 1) / 2
```

实现使用双倍整数秩 `r2 = 2R = 2L + t + 1`，平均秩中心对应 `n + 1`。定义：

```text
Dx = Σ_groups t · (r2x − (n + 1))²
Dy = Σ_groups t · (r2y − (n + 1))²
A  = Σ_(x,y) count(x,y) · r2x(x) · r2y(y)
D  = A − n · (n + 1)²
rho = D / sqrt(Dx · Dy)
```

该式等价于平均秩的 Pearson 相关，因此自然包含全部并列修正。`D`、`Dx`、`Dy` 和并列分子均以整数保存，避免大样本下的抵消误差。

## 快速开始

```bash
cargo test --all-targets
python3 acceptance.py
python3 run_all_tests.py
```

`run_all_tests.py` 会依次执行格式检查、Rust 测试、Clippy `-D warnings`、Python 独立验收、release 构建和 1000 万条性能闸门，并写入 `artifacts/run-all-report.json`。也可以运行：

```bash
bash scripts/run_checks.sh
```

## CLI 用法

每个文件视为一个分片，按命令行给定顺序合并；不传文件时读取标准输入：

```bash
cargo run --release --bin rankcorr -- shard-1.csv shard-2.csv shard-3.csv

printf '1,2\n1,3\n2,3\n2,4\n' | cargo run --release --bin rankcorr
```

支持：

- CSV/TSV：`x,y` 或 `x\t y`，自动跳过 `x,y` 表头和 `#` 注释。
- 空白分隔的两列数值。
- JSON 数组行：`[1.0, 2.0]`。
- JSON 对象行：`{"x": 1.0, "y": 2.0}`。
- 缺失标记：空字符串、`null`、`none`、`nil`、`na`、`n/a`、`missing`。
- `NaN` 作为无效有序值单独计数。

输出示例字段：

```json
{
  "valid_count": 8,
  "missing_count": 1,
  "invalid_count": 1,
  "distinct_x": 4,
  "distinct_y": 5,
  "distinct_pairs": 8,
  "rho": 0.9192723907499135,
  "rho_defined": true,
  "status": "ok",
  "tie_correction_x": 2.0,
  "tie_correction_y": 1.5,
  "exact": {
    "cross_deviation": 148,
    "rank2_ss_x": 160,
    "rank2_ss_y": 162,
    "tie_numerator_x": 24,
    "tie_numerator_y": 18
  }
}
```

状态枚举为 `ok`、`empty`、`single_observation`、`constant_x`、`constant_y`、`constant_both`。

## 库 API

通用键类型要求 `Ord + Hash + Eq + Clone`，因此可直接使用 `i64`、`String` 或项目提供的 `OrderedF64`（将 binary64 映射为全序键，并合并 `+0.0/-0.0`）：

```rust
use rank_correlation::{OrderedF64, RankSummary};

let mut shard = RankSummary::<OrderedF64>::new();
shard.update(OrderedF64::new(1.0).unwrap(), OrderedF64::new(2.0).unwrap());
shard.update_option(Some(OrderedF64::new(2.0).unwrap()), None);

let mut other = RankSummary::<OrderedF64>::new();
other.update(OrderedF64::new(2.0).unwrap(), OrderedF64::new(3.0).unwrap());

shard.merge(other);
let result = shard.result();
println!("{}", result.to_json());
```

可运行完整示例：

```bash
cargo run --release --example quickstart
```

## 性能与资源

基准命令：

```bash
cargo run --release --bin bench_throughput -- \
  --updates 10000000 --distinct-x 4096 --distinct-y 4096 \
  --rounds 3 --workload mixed \
  --json artifacts/benchmark-report.json
```

本机为 AMD Ryzen 7 9700X、Rust 1.100、release 单进程。已生成报告：

| 负载 | 更新数 | 不同联合键 | 中位吞吐 | 峰值 RSS |
| --- | ---: | ---: | ---: | ---: |
| 随机高基数 `mixed` | 10,000,000 | 约 7,532,304 | 10,978,017 updates/s | 667,368 KB |
| 固定循环 `cyclic` | 10,000,000 | 4,096 | 185,164,364 updates/s | 3,364 KB |
| 高并列 `tie` | 10,000,000 | 65,536 | 121,223,047 updates/s | 8,460 KB |

基准计时覆盖确定性数据生成和 `RankSummary::update`，不包含最终排序结算。高基数负载下仍达到目标的约 2.20 倍；固定取值负载的内存只对应少量不同键。

## 工程结构

- `src/summary.rs`：可合并摘要、分片合并、整数秩矩和结果计算。
- `src/result.rs`：结果结构、状态枚举和 JSON 序列化。
- `src/value.rs`：`OrderedF64` 全序键及零值并列处理。
- `src/hash.rs`：零依赖确定性快速哈希与 map 类型。
- `src/main.rs`：`rankcorr` CLI。
- `src/bin/bench_throughput.rs`：吞吐基准和 JSON 报告。
- `examples/quickstart.rs`：库用法示例。
- `tests/parity.rs`：随机参考、分片等价、变换不变、边界和内存增长测试。
- `tests/cli.rs`：CLI 端到端测试。
- `acceptance.py`：标准库独立高精度验收。
- `run_all_tests.py`、`scripts/run_checks.sh`：一键检查入口。
- `artifacts/`：验收和基准 JSON 证据。
