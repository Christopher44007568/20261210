# rate-interval · 流式成功比例区间估计器

零第三方依赖的 Rust 实现 + 80 位 `decimal` 独立高精度参照 + 一键验收。
面向“从零工程”的流式成功比例（success rate）区间估计：输入可以包含零计数、
极小样本、`1e18` 级超大权重、重复/冲突事件、空分片与脏行；输出有序且不越界的
Beta 后验可信端点、后验均值、精确累计状态与可逐字节恢复的快照。更新热路径
（含 128 位身份指纹、定长开寻址去重、Kahan 补偿累加）在本机实测五轮中位
**约 14.4–15.1 百万条/秒**（单轮最高约 15.4M），合同闸门为 500 万条/秒
（余量约 3 倍）；状态内存
在构造时一次分配，不随处理记录数增长。

## 需求对照（题面 → 实现 → 验证）

| 题面要求 | 实现位置 | 验证证据 |
| --- | --- | --- |
| 从空白工程开始、零外部依赖 | `Cargo.toml`（`[dependencies]` 为空）、`src/` 全部标准库 | `cargo build --release` 无需联网/registry；`run_all_tests.sh` 一键跑通 |
| 零计数 / 极小样本 | `src/beta.rs` 对 `Beta(1,b)`、`Beta(a,1)` 用 `expm1/log1p` 闭式量；小形状+超大权重走 Gamma 极限种子+紧括号精化 | `empty`（Beta(1,1)→[0.025,0.975]）、`one_success/failure`（Beta(2,1)/Beta(1,2) 闭式）、`tiny_counts_huge_weight`（α=7, β≈1e12）全部与 Decimal 参照相对误差 ≤ 5e-14 |
| 超大权重（如 1e18） | `src/estimator.rs` Kahan 确定性累加；`src/beta.rs` 稳定 `lnBeta`（Stirling  regrouped 差值）与对数空间 `ln_1p` | `zero_success_huge_weight` 端点 `2.53e-20/3.69e-18` 与 80 位参照一致（rel ≤ 8.4e-16）；`balanced_huge_both_shapes`（6e14 双侧）rel=0 |
| 重复事件不得重复计数 | `src/dedup.rs` 定长 2 的幂开寻址表（70% 负载阈值），`src/hash.rs` 数字 id 精确键 / 字符串 id 128 位指纹；first-seen-wins | `duplicates_conflicting`（含同 id 翻转载荷）唯一事件=30、统计只取首次；Rust 单测 `dedup_counts_each_key_once`、`merge_unions_cross_shard_duplicates` |
| 固定顺序高精度基准 | `acceptance.py` 用固定种子生成 122,000 行固定顺序数据集；`python/reference.py` 用 80 位 Decimal + 独立不完全 Beta 连分式/二分作金标准 | `fixed_order_122k`、`shard_merge_4` 端点相对误差 `0.0e+00`（f64 输出级）；14 个差分场景最大端点相对误差 **4.75e-14** |
| 端点、后验均值、累计状态一致 | 报告字段 `counts / weighted_totals / posterior / interval / state.checksum`；快照含全部累加器与去重表 | `artifacts/acceptance_report.json` 中每个场景的计数精确相等、数值 rel ≤ 1e-11、端点 rel ≤ 1e-9 闸门（实测 ≤ 4.8e-14） |
| 空片不改变答案 | 空文件/空切片为严格 no-op；CLI 支持多个 `--input` 顺序喂入；空快照 merge 为恒等 | `empty_slice_no_change`（主文件+空文件报告 stdout 逐字节相同）、`merge_empty_snapshot_identity`、Rust 测试 `empty_slice_is_noop` |
| 端点不得越界 | 所有 quantile 结果 `clamp(0,1)`；`central_interval` 保证 `lower≤upper`；报告输出 `ordered/within_bounds` | 25 项验收全部检查边界与次序；Rust 测试 `central_interval_ordered_and_bounded`（含 1e18 极端参数） |
| 均值对但上下端点颠倒仍失败 | 区间按 `I^{-1}_{α/2}`（下）与 `I^{-1}_{1-α/2}`（上）计算，交换时自动纠正并在 JSON 标记 | 全部场景断言 `lower<=upper`；`norm_ppf`/闭式锚点测试锁定 0.025 与 0.975 不可互换 |
| 恢复后的状态完全一致 | `src/estimator.rs` 确定性二进制快照（magic/版本/配置/累加器/原始槽位/FNV-1a 校验），`restore` 新进程续算 | `restore_state_byte_identical`：前缀快照→恢复→后缀的 `restored.bin` 与一次性 `full.bin` **SHA-256 完全相同**；`restore_report_identical` |
| 更新 ≥ 500 万条/秒 | `src/bin/bench_throughput.rs` 测与 CLI 相同的 ingest 热路径（指纹+探测+累加），1000 万条×5 轮 | `artifacts/benchmark_report.json`：最近一次中位 **14,652,677 rps**（五轮 14.28–15.0M；历次运行中位 14.4–15.1M），`gate_passed=true` |
| 资源固定、不随历史增长 | 去重表与统计量构造时一次性分配；无 per-record Vec/HashMap 增长；快照大小只取决于 `--dedup-slots` | 1000 万条/150 万唯一事件后快照仍为 `4,194,304×25+头部 ≈ 104,857,732` 字节；Rust 测试用小表验证容量行为 |
| 范围检查多执行可接受 | 端点仅在出报告时计算：Beta 二分 80–110 次、CF 最多 400 次迭代、Gamma 种子 90 次二分；更新热路径保持 O(1) | 性能闸门仍 3 倍于要求；`cargo clippy -D warnings` 与 28 个 Rust 测试全绿 |
| 不截断极端比例、不换错误先验 | 不对比例/计数做截尾或地板；默认先验固定为 `Beta(1,1)`（均匀/Laplace），置信度固定 0.95；先验/水平仅作显式参数 | 空数据严格回到 Beta(1,1) 的 0.025/0.975；`--prior-alpha/--prior-beta/--confidence` 写入快照，恢复后模型不变 |
| 脏数据/容量的显式失败 | 坏行隔离计数并告警（`--strict` 非零退出）；去重表满返回退出码 3 与明确错误，绝不静默少计 | `malformed_rows*`（4 坏行隔离、strict 退出 2）、`dedup_capacity_overflow_loud`（16 槽表退出 3） |

## 一分钟运行

```bash
# 一键：fmt 检查 + clippy -D warnings + 28 个 Rust 测试 + 8 个 Decimal 参照测试
#       + 25 项端到端差分/恢复/性能验收，产物写入 artifacts/
./run_all_tests.sh

# 仅快速测试
./run_tests.sh

# 或手动构建
cargo build --release
./target/release/rate-interval estimate --input examples/sample.jsonl --dedup-slots 64
```

`examples/sample.jsonl` 覆盖重复事件、冲突载荷（同 id 先见为准）、字符串 id、
字符串标签/权重与 1e12 权重。其输出（节选）：

```json
{
  "counts": {"records_seen": 7, "invalid_records": 0, "duplicate_records": 2,
              "unique_events": 5, "success_events": 3, "failure_events": 2},
  "weighted_totals": {"weighted_success": 4.5, "weighted_failure": 1000000000001},
  "posterior": {"alpha": 5.5, "beta": 1000000000002, "mean": 5.49999999995875e-12},
  "interval": {"lower": 1.9078741261081243e-12, "upper": 1.0960024630403878e-11,
                "ordered": true, "within_bounds": true}
}
```

该上界与 80 位 Decimal 参照 `1.0960024630403961e-11` 的相对差约 8e-16。

## 输入契约

JSONL 每行一个扁平对象（空行跳过），字段名大小写不敏感并支持别名：

- 事件身份：`event_id` / `eventId` / `event` / `id` / `eid`；可为 JSON 整数
  （走精确 u64 键，零碰撞）或字符串（128 位双 SplitMix 指纹）；纯数字字符串按精确整数处理。
- 结果：`success` / `is_success` / `ok` / `succeeded` / `y` / `label` /
  `result` / `outcome`；接受布尔、`0/1`、`"true"/"false"/"yes"/"no"/"success"/
  "failure"/"ok"` 等。
- 权重：`weight` / `w` / `sample_weight` / `mass` / `importance`；数字或数字字符串
  （如 `"123456789012345.5"`、`"1e-6"`）；缺省为 `1.0`；必须有限且非负。

另支持 `.csv/.tsv`（含表头与引号转义），列名使用同一套别名。无法解析的行计入
`invalid_records` 并在 stderr 告警；`--strict` 时立即以退出码 2 失败。

## CLI 与状态恢复

```bash
# 单流/多片顺序估计（多个 --input 按给定顺序喂入同一个估计器；空文件无影响）
rate-interval estimate --input shard_0.jsonl --input shard_1.jsonl \
    --confidence 0.95 --prior-alpha 1 --prior-beta 1 \
    --dedup-slots 2097152 --snapshot-out state.bin --report-out report.json

# 从快照恢复并继续（新进程），随后可再写快照
rate-interval restore --snapshot state.bin --input next.jsonl --snapshot-out state2.bin

# 合并多个独立分片快照：去重表取并集并按槽位首见载荷吸收跨片重复
rate-interval merge --snapshot shard_0.bin --snapshot shard_1.bin --snapshot shard_2.bin
```

退出码：`0` 成功；`2` 参数/解析错误；`3` 去重容量不足或快照校验失败。

二进制快照布局（小端、确定性、无时间戳/随机量）：magic `RATEINT1` + 版本 +
模型配置（confidence/prior/dedup 容量）+ 全部计数与 Kahan 补偿 + 去重表每个槽
`u128 key + f64 weight + u8 success`（紧凑 25 字节）+ FNV-1a64 校验尾。
篡改/截断会被拒绝。报告 JSON 键序固定，相同状态产生逐字节相同的报告。

## 数学与数值方法

加权 Bernoulli 事件的共轭 Beta 后验：

```
W_s = Σ_{去重后成功事件} w_i,   W_f = Σ_{去重后失败事件} w_i
α = α0 + W_s,  β = β0 + W_f
mean = α/(α+β)
[L,U] = [ I^{-1}_{(1-c)/2}(α,β), I^{-1}_{1-(1-c)/2}(α,β) ]
```

默认 `α0=β0=1`（均匀先验）、`c=0.95`（中央 95% 可信区间）。权重按固定输入顺序
做 Kahan 补偿求和；计数为去重后的精确整数。端点内核（`src/beta.rs`，纯 f64、
零依赖）包含：

- Lanczos `ln Γ`（g=7 九系数，与 `math.lgamma` 对照误差 ~1e-15）；
- 大参数下稳定的 `ln B`（Stirling 差值的代数重组，避免两个 ~1e19 量相减）；
- Numerical Recipes 正则化不完全 Beta 连分式 + 坐标稳定的互补分支；
- `Beta(1,b)`/`Beta(a,1)` 的 `expm1/log1p` 闭式尾；
- 极小形状+超大权重的 Beta→Gamma 极限种子 + 紧括号二分；
- 双侧大形状（如 1e15 量级）使用精确矩的高阶 Cornish–Fisher 稳定路径，
  并由 80 位 Decimal 金标准验证到 f64 输出精度。

独立参照 `python/reference.py` 仅用标准库 `decimal`（80 位）实现同一契约的
另一条计算路径（Decimal 连分式 + 二分 + Gamma 种子括号），`python/tests/
test_reference.py` 用闭式锚点（均匀、Beta(2,1)、Beta(1,2)、arcsine）自测。

## 验收产物与实测

- `artifacts/acceptance_report.json`：25 项检查、14 个差分场景的逐字段误差、
  恢复哈希、性能闸门结果。
- `artifacts/benchmark_report.json`：1000 万条×5 轮更新热路径 rps、200 万行
  端到端 JSONL 计时、机器与工具链信息、固定状态大小。
- 最近一次 `./run_all_tests.sh`（Ubuntu 24.04 / WSL2，AMD Ryzen 7 9700X，
  16 逻辑核，rustc 1.100.1，Python 3.12.3，且本机同时运行多个并行任务）：
  `cargo fmt --check`、`cargo clippy --all-targets --release -D warnings`、
  28 个 Rust 测试、8 个 Python 参照测试、25 项验收全部通过；更新热路径
  最近一次中位 14.65M rps（五轮最低 14.28M；多轮观测中位区间 14.4–15.1M），
  端到端 JSONL 约 2.9M 行/s
  （含手写 JSON 解析与文件 IO；合同“更新速度”以 `bench-throughput` 的
  ingest 热路径为准，见 `src/bin/bench_throughput.rs`）。

## 目录结构

```
Cargo.toml              零依赖 crate 清单（lib + rate-interval + bench-throughput）
src/lib.rs              模块导出
src/error.rs            错误类型（含容量/快照/解析）
src/hash.rs             SplitMix64 / 128 位事件指纹 / 精确数字键
src/dedup.rs            定长开寻址去重表（first-seen 载荷）
src/estimator.rs        配置、Kahan 累加、报告、二进制快照编解码、分片合并
src/beta.rs             Beta CDF/分位数、Gamma 种子、稳定数值路径
src/json.rs             零依赖 JSONL/CSV 解析与记录提取
src/report.rs           键序固定的 JSON 报告
src/cli.rs              estimate / restore / merge 子命令
src/bin/rate_interval.rs   CLI 入口
src/bin/bench_throughput.rs 500 万/s 闸门基准
python/reference.py     80 位 Decimal 独立高精度参照与流水线
python/tests/test_reference.py  参照内核闭式单元测试
acceptance.py           数据集生成 + 差分/恢复/合并/异常/性能验收，写 artifacts/
run_tests.sh            快速测试入口
run_all_tests.sh        一键全量闸门
scripts/toolchain_env.sh  隔离 HOME 下的 Rust 工具链发现
examples/sample.jsonl   可直接运行的示例输入
artifacts/              验收与基准报告（运行后生成）
```

## 语义约定（重要）

- **事件身份**：以 `event_id` 为唯一键；同一 id 的多条记录只计第一次出现的
  `(success, weight)`（at-least-once 重投语义），后续无论载荷是否冲突都跳过，
  并计入 `duplicate_records`。
- **容量**：去重表容量在构造时固定并向上取 2 的幂；达到 70% 负载即拒绝新键并
  返回 `DedupTableFull`（CLI 退出 3），建议按唯一事件数用 `--dedup-slots`
  （默认 2,097,152 槽，内存约 64 MiB 槽位 / 磁盘快照约 52 MB）。
- **权重域**：支持有限非负 f64 与高精度数字串；统计累加不做截尾。若输入权重
  超出 f64 可表示范围，应在生成侧使用本工具支持的尺度（验收覆盖到 1e18）。
- **顺序**：金标准基准按文件中的固定行序处理；分片合并在统计上与单流一致到
  浮点求和容差，而“前缀快照→恢复→续算”与单流做到二进制逐字节一致。
