# delta-block-codec

面向 Rust 的无第三方依赖整数增量编码与批量解码组件。它把序列切成带锚点、计数、载荷编码和 CRC-32C 校验的独立块，支持大间隔、重复值、回退值、空块、任意切块和跨块拼接；坏块可被定位并跳过，不会改变后续合法块的解码状态。

## 保证

- **逐项相等**：`i64` / `u64` 往返后与输入完全一致；重复值不合并、不丢弃。
- **无溢出回绕**：`i64` 差值先在 `i128` 中计算，编码为“符号位 + 64 位无符号幅值”；解码后用 `i128` 重建并做范围检查。
- **空块**：`count = 0` 的帧是合法帧；多个空块可与非空块任意拼接。
- **跨块拼接**：每个块自带首值锚点，因此任意切块、独立编码后拼接都能还原同一序列。
- **错误隔离**：校验失败、长度越界、Varint/定宽载荷非法或数值越界只记录当前块；批量解码器会回到下一个可校验帧，后续块继续解码。
- **长度一致**：帧头声明的 `count` 求和等于严格解码结果长度；`original_count` 与 `decode` 结果一致。
- **有界工作内存**：编码器只分配输出缓冲和少量块元数据，不缓存整列中间结果；基准中的逻辑峰值分配/输出字节比值为 `1.000`。

## 快速使用

```rust
use delta_block_codec::{decode_i64, encode_i64};

fn main() -> Result<(), delta_block_codec::CodecError> {
    let values = vec![
        i64::MIN,
        0,
        i64::MAX,
        i64::MAX, // 大间隔与重复值
        -1,
        2,
        -100, // 回退值
    ];

    let encoded = encode_i64(&values)?;
    let decoded = decode_i64(&encoded)?;
    assert_eq!(decoded, values);

    assert_eq!(delta_block_codec::original_count(&encoded)?, values.len() as u64);
    Ok(())
}
```

显式按切块编码并拼接：

```rust
use delta_block_codec::{decode_i64_batch, encode_i64_blocks};

let chunks: Vec<&[i64]> = vec![&[1, 1, 2], &[], &[-3, i64::MAX], &[7, 7]];
let encoded = encode_i64_blocks(&chunks)?;
let report = decode_i64_batch(&encoded);

assert!(report.is_clean());
assert_eq!(report.values, vec![1, 1, 2, -3, i64::MAX, 7, 7]);
```

坏块隔离：

```rust
use delta_block_codec::{decode_i64_batch, BlockStatus};

let report = decode_i64_batch(&stream_with_one_corrupt_block);
assert_eq!(report.failures.len(), 1);
assert_eq!(report.reports[1].status, BlockStatus::ChecksumFailed);
// report.values 仍包含坏块前后所有成功块，且后续块逐项正确。
```

也可以使用 `encode_i64_chunked(values, block_size)`、`encode_i64_with_stats`、`decode_i64`、`decode_i64_batch`，以及对应的 `u64` API 和泛型 `encode::<i64>` / `decode::<i64>`。

## 线格式 v1

所有多块输出都是连续帧序列，没有全局头部：

| 偏移 | 长度 | 字段 | 说明 |
|---:|---:|---|---|
| 0 | 4 | magic | ASCII `IDB1` |
| 4 | 4 | `frame_len` | 小端 u32，包含 magic、头、载荷和 CRC |
| 8 | 1 | flags | bit0：`0`=Varint，`1`=Fixed；Fixed 时 bits1..4 为宽度码 |
| 9 | 1 | kind | `0`=i64，`1`=u64 |
| 10 | 8 | count | 块内元素数，u64 LE |
| 18 | 8 | anchor | 第一个元素的原始小端位模式；空块为 0 |
| 26 | variable | payload | 相邻差值 |
| `frame_len-4` | 4 | CRC-32C | 覆盖 magic 到 payload 末尾 |

两种载荷：

- `Varint`：每个差值编码为 `tag = (magnitude << 1) | negative` 的无符号 LEB128；最大 10 字节，适合重复、小增量和压缩场景。
- `Fixed`：块内差值使用 1、2、4、8、9 或 16 字节小端二补码；Fast 策略按扫描到的最大差值选择宽度，适合高吞吐路径。

默认 `encode_i64` / `encode_u64` 使用 `EncodingMode::Fast` 和每块 1,048,576 个元素的粒度。需要紧凑 Varint 时使用 `encode_chunked_with_stats_mode(..., EncodingMode::Varint)` 或 `encode_block`。

## 错误恢复

严格入口 `decode_i64` / `decode_u64` 在第一个帧错误处返回 `CodecError`。批量入口 `decode_i64_batch` 返回：

- `values`：按流顺序拼接的所有成功块值；
- `reports`：每个识别到的块的偏移、长度、类型、声明 count、解码 count 和状态；
- `failures`：结构化错误及块索引；
- `declared_count` / `decoded_count`：声明长度和实际产出长度。

CRC 失败时不把该块解码状态带入下一块。若损坏导致长度字段或截断边界不可信，批量解码器会从后续 `IDB1` 候选中寻找 CRC 合法的帧重新同步。集成测试覆盖中间块 CRC 损坏、25 字节截断、块间垃圾、最后一块损坏和随机切块。

## 测试与检查

```bash
./scripts/run_checks.sh
```

该脚本依次执行：

```bash
cargo fmt --all -- --check
cargo test --all-targets
cargo test --doc
cargo clippy --all-targets -- -D warnings   # 若安装了 clippy
./target/release/delta-block-bench --json artifacts/benchmark-result.json
./target/release/delta-block-bench --pattern all --required-gbps 0 \
  --json artifacts/stress-benchmark.json
```

当前测试共 18 个单元/集成测试和 1 个文档测试，包含：

- `i64::MIN/MAX` 全跨度、`u64` 极值和回退；
- 重复运行、空块、交错空块；
- 1 到 10,000 元素的固定切块和 300 组确定性随机序列；
- 两种编码模式、统计长度与实际长度；
- 坏块隔离、截断重同步和内存分配预算。

## 性能与内存

基准程序 `delta-block-bench` 使用固定种子生成数据，计时前预热并做完整往返校验。吞吐按输入原始字节数（每个 `i64` 8 字节）计算，同时输出编码字节数、中位/最快耗时、逻辑峰值分配比和 JSON。

```bash
cargo run --release --bin delta-block-bench -- \
  --elements 8000000 --iterations 7 --warmup 2 \
  --json artifacts/benchmark-result.json

cargo run --release --bin delta-block-bench -- \
  --pattern all --iterations 5 --required-gbps 0
```

在当前 Ubuntu 24.04 / AMD Ryzen 7 9700X / Rust 1.100 容器中，`scripts/run_checks.sh` 的默认核心增量闸门（8,000,000 个 i64，重复、小增量、回退三种分布，5 次计时中位数）最后一次结果为：

- `repeat`: `4.989 GB/s`
- `small_deltas`: `4.805 GB/s`
- `rollback`: `4.763 GB/s`
- 三种模式的 `memory_ratio_peak_to_encoded` 均为 `1.000`，往返校验全部通过。

`artifacts/stress-benchmark.json` 额外记录 `large_gaps` 与 `mixed_random` 两个全跨度最坏分布；这些数据的相邻差值可达到 65 位范围，Fast 模式会选择 9 字节定宽有符号差值（普通 i64 差值仍使用 1/2/4/8 字节）。该分布的编码输出约为原始输入的 1.12 倍，且每轮需要分配大块输出，因此按原始输入字节计算的吞吐低于核心小增量分布；所有项仍逐项精确往返，内存比值为 `1.000`。不同 CPU、负载和分配器下数值会变化，应以本机脚本结果为准。

## 目录

- `src/lib.rs`：公共 API 和 `i64` / `u64` 包装。
- `src/format.rs`：帧头、标志、魔数、长度和 CRC 校验。
- `src/codec.rs`：安全 Delta 运算、两种载荷解码和 `IntegerCodec`。
- `src/encode.rs`：Fast/Varint 编码、统计和分块入口。
- `src/decode.rs`：严格整段解码与原始 count 统计。
- `src/batch.rs`：可恢复批量解码和逐块报告。
- `src/crc.rs`：CRC-32C，x86_64 SSE4.2 硬件加速并带软件回退。
- `src/varint.rs`：规范 LEB128 编解码。
- `tests/`：往返、模糊切块、错误隔离和内存预算测试。
- `src/bin/bench_throughput.rs`：无第三方依赖基准和 JSON 报告。
