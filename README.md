# csr-transpose

零依赖 Rust CSR 稀疏矩阵转置批处理组件。它面向包含重复坐标、空行/空列、
`u64` 坐标和极端列宽的输入，输出确定性的规范 CSR，并提供与逐元素字典
参考实现逐位一致的重复项求和顺序。

## 语义约定

- 标准稠密 CSR 使用 `CsrMatrix { rows, cols, row_ptr, col_idx, values }`，
  其中 `row_ptr`、`col_idx` 均为 `Vec<u64>`，数值默认是 `f64`。
- 输入不要求每个行内的列索引有序，也不要求坐标唯一。
- `transpose` 输出的第 `c` 行对应输入第 `c` 列；输出 `col_idx` 是按升序
  排列的原始行号。
- 相同 `(row, column)` 的重复项按输入 CSR 的扁平遍历顺序做左折叠求和，
  与 `HashMap`/字典参考实现的 `entry += value` 顺序一致；测试比较
  `f64::to_bits()`，因此不会把求和顺序漂移误判为通过。
- 默认 `ZeroPolicy::Canonical`：先跳过精确零输入，再删除重复求和后恰好为
  零的规范组。另提供 `SkipInputOnly` 和 `Preserve` 策略。
- 稠密输出包含所有空输出行，相邻相同的 `row_ptr` 即表示空行/空列。
- 对规范结果连续转置满足 `T(T(M))` 稳定；`T(T(T(M))) == T(M)`。
- 当列域大到无法分配 `cols + 1` 个指针时，使用 `transpose_wide` 返回
  `WideCsrMatrix`：只列出非空逻辑行 `active_rows` 和对应紧凑指针；
  已覆盖 `column = u64::MAX - 1` 这类极端 ID。

## 快速使用

```rust
use csr_transpose::{transpose, CsrMatrix};

fn main() -> csr_transpose::Result<()> {
    // 3 行、4 列；第 1 行为空，行内列顺序故意无序。
    let matrix = CsrMatrix::new(
        3,
        4,
        vec![0, 2, 2, 3],
        vec![1, 0, 0],
        vec![1.0, 2.0, 3.0],
    )?;

    let transposed = transpose(&matrix)?;
    println!("{} x {}", transposed.rows, transposed.cols);
    Ok(())
}
```

批处理使用 `transpose_batch(&[matrix])` 或保持输出顺序的
`transpose_batch_parallel(&[matrix])`。

## 性能与内存设计

快速路径不使用逐元素嵌套字典：

1. 扫描 CSR 行指针，按目标列统计保留项数量。
2. 将计数转换为游标，执行一次稳定计数放置；按输入行升序和行内存储顺序
   写入，因此同一目标列天然按原始行排序，重复坐标保持原始出现顺序。
3. 在同一组 `col_idx/values` 缓冲区内原地合并相邻重复坐标并执行零值规则，
   然后重写最终 `row_ptr`。
4. 算法主路径复杂度为 `O(rows + cols + nnz)`，没有 `HashMap` 热路径，也
   不需要依赖输入天然有序。
5. 稠密路径只额外使用一个 `cols + 2` 的指针向量和两个长度为保留项数的
   输出缓冲；合并直接在输出缓冲内完成。极端宽列走独立的显式排序宽表路径，
   排序键包含 `(column, row, input_order)`。

## 验证命令

```bash
cargo fmt --all -- --check
cargo clippy --all-targets --release -- -D warnings
cargo test --release --all-targets
cargo run --release --bin csr-acceptance
cargo run --release --bin csr-bench -- gate
```

验收程序会运行手工边界、`u64::MAX` 宽列、32 组随机差分和批处理检查，并写入
`artifacts/acceptance.json`。集成测试 `tests/correctness.rs` 包含 8 组测试，
其中有 96 个随机种子、三种零值策略、位精确求和、多次转置和 2000 万列
稠密宽度。

基准门禁由 `csr-bench gate` 启动独立 worker，分别测量优化实现和字典基线，
并用全局分配器与 `/proc/self/status` 统计堆峰值和 RSS。默认规模为
`nnz = 2_000_000`、`rows = cols = 200_000`、约 8% 重复坐标和周期性零值。
仓库内 `artifacts/benchmark-report.json` 保存最近一次门禁的完整 JSON。该次
运行在共享机器上同时有其他任务，关键结果为：

- 优化实现 5 次计时中位约 `35.21 ms`，字典基线 3 次计时中位约 `441.21 ms`；
- 中位加速比 `12.53x`，门禁阈值为 `6.0x`；
- 输入与最终输出逻辑结构总量 `64,522,080` 字节；
- 跟踪堆峰值 `67,073,105` 字节，比值 `1.0395`，门禁阈值 `1.3`；
- `VmHWM` RSS 为 `69,328,896` 字节，相对结构总量比值 `1.0745`。

基准计时会随并行负载波动；`csr-bench gate` 始终以本次子进程测得的中位
加速比和堆内存比执行硬性判定，失败时返回非零退出码。

可调整规模，例如：

```bash
cargo run --release --bin csr-bench -- gate \
  --nnz 8000000 --rows 400000 --cols 400000 \
  --unique-coords 7360000 --iters 5
```

## 目录

- `src/matrix.rs`：CSR 数据结构、校验和三元组构造。
- `src/transpose.rs`：计数转置、原地重复求和、零值过滤和结构字节统计。
- `src/wide.rs`：极端列宽的稀疏活动行表示与排序宽表转置。
- `src/reference.rs`：逐元素字典参考和位级 CSR 比较。
- `src/batch.rs`：顺序/并行批处理。
- `src/generate.rs`：确定性测试与基准数据生成器。
- `src/bin/acceptance.rs`：交付验收程序。
- `src/bin/bench.rs`：速度、内存门禁和子进程 worker。
- `tests/correctness.rs`：边界、差分、稳定性和性能语义测试。

Repository initialized for 20261210.
