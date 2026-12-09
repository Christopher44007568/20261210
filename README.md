# bitbatch — Rust 位图批量集合组件

`bitbatch` 是一个零第三方依赖、纯 safe Rust 的混合块位图库，面向大量 `u64`
整数 ID 的交集、并集、差集、对称差和成员查询。它同时覆盖密集域、稀疏高 ID、
空集、`u64::MAX` 等极端边界和重复输入，并提供带校验的无损二进制序列化。

## 硬约束对照

| 需求 | 实现与验证 |
| --- | --- |
| 交、并、差与成员查询必须和参考一致 | 集成测试用 `std::collections::HashSet` 做独立参考，覆盖固定边界、32 组种子随机、重复 ID、稠密多块、稀疏 `u64` 高 ID 和批量多集合 |
| 密集、稀疏、空集、极端边界、重复 ID | `tests/correctness.rs` 共 9 个测试；`tests/memory_budget.rs` 另覆盖内存形态 |
| 序列化后语义不变、不能丢元素 | 自定义 `BBM1` 格式保留完整 `u64` 块键和全部低位；CRC32、计数、严格排序/长度校验，截断或篡改立即返回 `Error`；每个集合运算结果都做 encode/decode 比较 |
| 吞吐达到逐元素哈希方案 12 倍 | `bitbatch-bench` 对同一工作负载比较 `HashSet<u64>` 内核；正式 release 实测最低加速 `16.82x`，交/并/差为数百至两千倍 |
| 内存不超过输入位图总大小 1.3 倍 | 混合 Array/Bits 容器按块压缩；`Bitmap::memory_bytes()` 统计 chunk 与堆容器；内存测试检查稠密重叠、离散块、超高稀疏块和 8 集合批量累加均低于 `1.30x`，正式稠密工作负载结果/输入为 `0.502x` |
| 允许有界压缩预算，但不能丢高位或改变重复语义 | 每个 65,536-ID 块最多 1024 个 `u64` 字（8 KiB）；排序唯一值不超过 4096 时使用 `u16` 数组，否则使用定长位图；所有 ID 按完整 `u64` 分块，不做 `u32` 截断；重复 ID 在构造时去重 |
| 不能延迟到查询时才报错 | 序列化在 `decode`/`load` 时完整解析并校验；非法版本、魔数、计数、容器、尾部字节和校验和均立即返回 `Result` |

## 数据结构

ID 空间按 16 位低位分块：

```text
block_key = id >> 16          // 完整 u64 高位，不丢弃任何 bit
low       = id as u16         // 块内 65,536 个位置
id        = (block_key << 16) | low
```

每个 `Chunk` 按 `block_key` 升序保存，块内容有两种形态：

- `Container::Array(Vec<u16>)`：保存严格升序、去重的块内 ID；条目数不超过
  `SPARSE_LIMIT = 4096` 时使用，数组最坏为 8 KiB。
- `Container::Bits(Box<[u64; 1024]>)`：稠密块使用 8 KiB 定长位图；交、并、
  差按 64 位字执行，交集/差集后若点数降到阈值内会自动转回紧凑数组。

块间运算使用有序归并；数组对数组使用线性归并，位图对位图使用字并行
`&`、`|`、`& !`、`^`，数组与位图混合时只遍历较小数组并做 O(1) 位测试。

## 快速使用

库本身没有外部依赖。典型 API：

```rust
use bitbatch::Bitmap;

fn main() -> bitbatch::Result<()> {
    // 重复 ID 会被去重；输入顺序不影响集合语义。
    let left = Bitmap::from_ids([0, 1, 2, 65_535, 65_536, u64::MAX, 1, 2]);
    let right = Bitmap::from_ids([2, 3, 65_535, 65_537, u64::MAX]);

    let intersection = left.intersection(&right);
    let union = left.union(&right);
    let difference = left.difference(&right);
    let _symmetric = left.symmetric_difference(&right);

    assert!(left.contains(u64::MAX));
    assert_eq!(intersection.to_ids(), vec![2, 65_535, u64::MAX]);

    // 有序批量成员查询；任意顺序可使用 contains_many。
    let queries = vec![0u64, 2, 65_535, u64::MAX];
    let flags = left.contains_many_sorted(&queries);
    assert_eq!(flags, vec![true, true, true, true]);

    // 无损序列化与文件往返；损坏数据返回 Err 而不是静默丢元素。
    let bytes = union.encode();
    let restored = Bitmap::decode(&bytes)?;
    assert_eq!(restored, union);

    union.save("target/union.bmb")?;
    let loaded = Bitmap::load("target/union.bmb")?;
    assert_eq!(loaded, union);

    // 多集合批量运算。
    let sets = [&left, &right, &intersection];
    let all_union = Bitmap::union_many(&sets);
    let all_intersection = Bitmap::intersect_many(&sets).expect("non-empty batch");
    let _base_minus = Bitmap::difference_many(&left, &[&right]);

    println!("union ids: {:?}", all_union.to_ids());
    println!("intersection ids: {:?}", all_intersection.to_ids());
    println!("difference ids: {:?}", difference.to_ids());
    Ok(())
}
```

也可以直接运行内置演示和自检：

```bash
cargo run --release --bin bitbatch -- selftest
cargo run --release --bin bitbatch -- demo
```

## 序列化格式

`encode` 生成小端二进制格式 `BBM1`：

```text
magic:        b"BBM1"
version:      u16 = 1
flags:        u16 = 0
count:        u64                 // 去重后的 ID 总数
chunk_count:  u64
chunk*:
  key:        u64                // 完整 id >> 16
  kind:       u8                 // 1 = Array, 2 = Bits
  payload_len:u32
  Array:      u16 count + sorted u16 values
  Bits:       u32 word_count=1024 + 1024 u64 words
crc32:        u32 over all preceding bytes
```

`Bitmap::save` 先写同目录临时文件、`sync_all` 后原子重命名；`Bitmap::load`
读取并执行完整解码和校验。

## 测试与验收

一键检查（格式、全部测试、release 构建、快速性能/内存门禁）：

```bash
./scripts/check.sh
```

只运行 Rust 测试或静态检查：

```bash
cargo test --all-targets
cargo clippy --all-targets -- -D warnings
cargo fmt --all -- --check
```

快速门禁：

```bash
cargo run --release --bin bitbatch-acceptance -- --quick
```

正式基准与 12× 门禁：

```bash
./scripts/bench.sh formal
# 等价于：
cargo run --release --bin bitbatch-bench -- \
  --json artifacts/benchmark-result.json --assert-speedup 12
```

验收程序会：

1. 检查空集、边界 ID、序列化损坏拒绝；
2. 在确定性稠密工作负载上把四种操作与 `HashSet` 参考逐元素比较；
3. 对交、并、差结果执行序列化往返；
4. 用中位耗时比较 bitmap 与逐元素 `HashSet`，任一操作低于 `12.0x` 即退出非零；
5. 检查结果位图结构内存 / 输入位图结构内存不超过 `1.30x`；
6. 写入 `artifacts/acceptance-report.json` 或 `artifacts/benchmark-result.json`。

## 本机实测口径

在当前 Ubuntu 24.04、16 核容器、Rust 1.100、`release`（thin LTO、
`codegen-units=1`）下，正式工作负载为域 `2^20`，左集合 628,951 个 ID、
右集合 524,359 个 ID；基线是同语义的 `std::collections::HashSet<u64>`
逐元素实现，取 15 次采样中位数：

| 操作 | Bitmap 中位耗时 | HashSet 中位耗时 | 加速 |
| --- | ---: | ---: | ---: |
| intersection | 0.0153 ms | 15.1886 ms | 990.78x |
| union | 0.0085 ms | 16.4736 ms | 1947.23x |
| difference | 0.0138 ms | 16.1026 ms | 1163.48x |
| contains_batch（628,951 个有序查询） | 0.3532 ms | 5.7902 ms | 16.39x |

该轮最低加速为 `16.39x`；同日验收程序的正式运行最低为 `16.09x`，均高于
`12x` 门禁。稠密工作负载中两个输入 Bitmap 的结构内存为
263,232 字节，各运算结果内存比例最高为 `0.502x`。性能随 CPU、负载和采样
策略变化，因此仓库内置门禁以退出码和 JSON 报告为准，而不是只依赖文档数字。

## 项目结构

```text
Cargo.toml
scripts/check.sh                 # 一键格式/测试/构建/快速验收
scripts/bench.sh                 # quick/formal/acceptance 入口
src/lib.rs                       # 公开 API 与模块导出
src/error.rs                     # 错误类型
src/block.rs                     # 块常量、Array/Bits 容器和位操作
src/ops.rs                       # 块内容的交/并/差/对称差内核
src/bitmap.rs                    # Bitmap、迭代器、批量 API 和内存统计
src/serialize.rs                  # BBM1 编解码、CRC32、原子文件读写
src/benchmark.rs                 # 确定性工作负载、HashSet 对照和报告
src/main.rs                      # bitbatch selftest/demo CLI
src/bin/bench.rs                 # bitbatch-bench CLI
src/bin/acceptance.rs            # bitbatch-acceptance 门禁 CLI
tests/correctness.rs             # 参考等价、边界、重复和序列化测试
tests/memory_budget.rs           # 内存比例与多形态工作负载测试
```
