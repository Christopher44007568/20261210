# ordered-stream-merge

零第三方依赖的 Rust 多路有序流合并器，面向 100 个来源、分块到达、稳定同分、空来源和动态结束场景。核心顺序与全量稳定参考一致：

```text
(key 升序, source 编号升序, source 内原始顺序)
```

source 编号从 `0` 开始；编号越小优先级越高。同一来源跨块的相同键保持块内和块间顺序，已返回 `None` 的来源会被永久关闭，合并器不会再次调用它的 `next_block`。

## 验收结果

一键检查 `python3 run_all_tests.py` 当前全部通过，报告写入 `artifacts/run-all-report.json`：

- Rust 集成测试：`9/9` 通过，覆盖 100 来源、随机高基数、高并列、空源、跨块同分、任意输出块大小、关闭来源不复活和并行分组。
- Rust 差分/生命周期验收：`30/30` 通过，报告在 `artifacts/acceptance-report.json`。
- `cargo fmt --all -- --check` 通过。
- `cargo clippy --all-targets -- -D warnings` 通过。
- 内存闸门（100 来源、每块 1024 条 `Record<i64,u64>`、每源 20 块、共 2,048,000 条）：
  - `RunHeapMerger` 额外峰值 `32,768 B`，相对当前块输入 `1,638,400 B` 的比率为 `0.020`。
  - `MultiWayMerger` 额外峰值 `98,304 B`，比率为 `0.060`；上限为 `1.2`。
- 性能闸门（同样 100 来源、共 2,000,000 条；基线为同一分块源上的 `HeapChunkMerger` 逐项堆刷新）：

| 负载 | 块大小 | 逐项堆中位耗时 | 游程批合并中位耗时 | 加速比 | 优化吞吐 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 高并列 `high_tie`（键域 64） | 256 | 37.186 ms | 5.689 ms | **6.54x** | 351.5M records/s |
| 来源区间 `source_ranges` | 1024 | 31.519 ms | 6.049 ms | **5.21x** | 330.6M records/s |

两份原始 JSON 分别在 `artifacts/benchmark-runheap-tie.json` 和 `artifacts/benchmark-runheap-ranges.json`。基准计时只包含合并和校验和，确定性数据生成在计时外；每次运行都比较优化引擎与逐项堆的计数和校验和。

## 快速开始

在 Cargo.toml 中加入本地路径依赖：

```toml
[dependencies]
ordered-stream-merge = { path = "." }
```

使用推荐的游程批合并器按块消费：

```rust
use ordered_stream_merge::{Record, RunHeapMerger, VecBlockSource};

fn main() {
    let sources = vec![
        VecBlockSource::new(vec![
            vec![Record::new(1_i64, "a"), Record::new(2, "b")],
            vec![Record::new(3, "c")],
        ]),
        VecBlockSource::new(vec![vec![Record::new(1_i64, "d")]]),
    ];

    // Iterator 的每个 Item 是一个有序输出块；也可以调用 next_batch(n)。
    let merger = RunHeapMerger::new(sources, 65_536);
    for chunk in merger {
        for record in chunk {
            println!(
                "key={} source={} sequence={} value={:?}",
                record.item.key, record.source, record.sequence, record.item.value
            );
        }
    }
}
```

完整可运行示例见 `examples/quickstart.rs`：

```bash
cargo run --release --example quickstart
```

## 自定义分块来源

实现 `BlockSource` 即可接入真实存储、网络分片或生成器。每个 `next_block` 返回一个非递减块；`Some(Vec::new())` 表示空块但不关闭来源，`None` 表示动态结束：

```rust
use ordered_stream_merge::{BlockSource, MergeItem, Record};

struct LazySource {
    source_id: usize,
    next_block: usize,
}

impl BlockSource for LazySource {
    type Item = Record<i64, u64>;

    fn next_block(&mut self) -> Option<Vec<Record<i64, u64>>> {
        if self.next_block >= 10 {
            return None;
        }
        let block = (0..128)
            .map(|offset| {
                let index = self.next_block * 128 + offset;
                Record::new((index / 8) as i64, index as u64)
            })
            .collect();
        self.next_block += 1;
        Some(block)
    }
}
```

库还提供：

- `VecBlockSource<I>`：接管并逐个转移 `Vec<Vec<I>>` 中的块，不克隆记录。
- `FnBlockSource<F, I>`：把 `FnMut() -> Option<Vec<I>>` 适配为来源。
- `&mut S` 的 `BlockSource` 透传实现，方便测试中保留计数源。

## 引擎选择

- `HeapChunkMerger`：教科书式小顶堆，每个输出记录执行一次弹出和刷新；它是性能基线，也可用于对照。
- `RunHeapMerger`：推荐的高吞吐稳定路径。弹出最小来源后，以堆中下一个来源头为边界，连续输出当前来源所有满足 `(key, source)` 顺序的游程，并可跨越块边界；堆刷新次数按游程数而不是记录数计算。在高并列、块内连续和来源区间负载上达到 5x–7x。
- `MultiWayMerger`：屏障批量合并器。它根据所有当前块尾的最小 `(tail_key, source)` 构造安全屏障，收集可证明不会被未加载块插空的前缀，再做稳定按键排序；收集顺序本身按来源编号和源内顺序排列，因此稳定排序不会改变同分优先级。提供硬上限 `next_chunk(max)` 和自然批 `next_batch(target)`。
- `ParallelMultiWayMerger`：可选多线程版本。来源按连续编号分组，组内使用 `RunHeapMerger`，工作线程通过有界同步通道发送块；中心用小堆合并各组的有序流。要求来源和记录为 `Send`。全局顺序仍由 `(key, source, sequence)` 决定。

所有引擎都不会全量载入某个来源；单线程引擎通常只保留每个活跃来源的一个当前块和一个输出块。允许的有限预读体现在游程跨块时顺序拉取后续块，但旧块会立即释放，不会把每个来源全部缓存。

## 常用命令

```bash
# 完整一键检查与性能/内存闸门
python3 run_all_tests.py

# 仅运行 Rust 测试
cargo test --all-targets

# 独立差分与生命周期验收
python3 acceptance.py

# 复现高并列 4 倍性能闸门
cargo run --release --bin bench_merge -- \
  --engine runheap --workload tie --sources 100 \
  --items-per-source 20000 --block-size 256 --rounds 5 \
  --seed 20261210 --json artifacts/benchmark-runheap-tie.json

# 复现来源区间 4 倍性能闸门
cargo run --release --bin bench_merge -- \
  --engine runheap --workload ranges --sources 100 \
  --items-per-source 20000 --block-size 1024 --rounds 5 \
  --seed 20261210 --json artifacts/benchmark-runheap-ranges.json

# 内存比率检查
cargo run --release --bin memory_check -- \
  --engine runheap --sources 100 --block-size 1024 \
  --blocks-per-source 20 --chunk 1024 \
  --json artifacts/memory-runheap.json
```

`bench_merge` 还支持 `random`、`shared` 负载和 `round`、`batch`、`parallel` 引擎，便于定位不同数据分布下的行为。

## 工程结构

- `src/item.rs`：`MergeItem`、`Record` 和带来源/序号的 `MergedItem`。
- `src/source.rs`：`BlockSource` 及内置来源适配器。
- `src/baseline.rs`：逐项小顶堆基线。
- `src/runheap.rs`：游程批小顶堆高速引擎。
- `src/merge.rs`：安全屏障 + 稳定批量排序引擎。
- `src/parallel.rs`：可选分组并行合并。
- `src/reference.rs`：全量排序参考与校验和。
- `tests/merge.rs`：随机差分、边界、生命周期和并行测试。
- `src/bin/merge_acceptance.rs`：30 项端到端验收。
- `src/bin/bench_merge.rs`：基线/优化基准和 JSON 报告。
- `src/bin/memory_check.rs`：惰性分块源和分配器峰值内存比率。

本项目不依赖第三方 crate，使用 Rust 1.82+ 即可；实际验证工具链为 Rust 1.100.1。
