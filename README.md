# dotstream — 跨块等价的 Graphviz DOT 流解析器

`dotstream` 是一个零第三方依赖的 Rust 实现，用于把任意字节边界到达的 Graphviz DOT 流解析为稳定的节点、边、属性、子图作用域和错误位置事件。核心目标不是“先读完整文件再解析”，而是让 `feed(chunk)` 的切块方式不改变结果。

## 一键验证

```bash
./run_tests.sh
```

脚本会依次执行：

- `cargo fmt --all -- --check`
- `cargo clippy --all-targets --release -- -D warnings`
- `cargo test --release --all-targets`
- 发布 CLI 的 100 MB/s / 1.5× 状态门禁
- `python3 scripts/acceptance.py` 端到端 CLI 与分块差分

当前环境已完整通过。最后一次 `./run_tests.sh` 的 Release 基准报告保存在 `artifacts/benchmark-report.json`：100,000,000 字节负载、64 KiB 块、7 轮，最佳 `122.49 MB/s`，中位 `116.84 MB/s`；解析器记账状态高水位 `917,728` 字节，进程峰值 RSS `3,530,752` 字节，远低于输入的 1.5 倍上限。

## 需求覆盖

| 要求 | 实现位置与行为 | 验证 |
| --- | --- | --- |
| 注释 | 支持 `//` 行注释、`/* ... */` 块注释和 Graphviz 的 `#` 行注释；注释状态可跨块 | `tests/semantics.rs`、`tests/chunk_equivalence.rs` |
| 引号转义 | `"..."` 增量扫描，`\"` 不会结束字符串；按 Graphviz 语义只保证转换 `\"`，`\\`、`\n` 等其他转义对保留；支持跨 UTF-8 字节切块 | `tests/semantics.rs` |
| 属性表 | 支持 `[k=v, k=v]`、无逗号空格分隔、相邻多个 `[...]`、分号/逗号分隔、引号/裸值/数字/HTML 风格值和 `+` 拼接 | `tests/semantics.rs`、`scripts/acceptance.py` |
| 子图 | 支持 `graph/digraph/strict`、`subgraph [id]`、`cluster [id]` 和匿名 `{ ... }`；维护 `scope_id`、`parent` 和 `scope_path` | `tests/semantics.rs`、`tests/fixtures/complex.dot` |
| 无名边与边链 | 支持 `->`、`--`、`a -> b -> c` 相邻链接；逗号节点表和 `A -> { B C }` 会按 DOT 语义展开为笛卡尔边 | `tests/semantics.rs` |
| 任意端口切分 | 支持 `node:port`、`node:compass`、`node:port:compass`；冒号、端口名、引号、罗盘点和多字节字符都可被块边界拆开 | `tests/chunk_equivalence.rs` 逐字节测试 |
| 跨块一致性 | 同一输入的整块、每个二元切点、固定块大小和 96 个确定性随机切块产生相同事件/图模型/错误 | `tests/chunk_equivalence.rs`、`tests/errors.rs` |
| 错误位置一致 | `DotError.pos.offset` 是相对输入首字节的绝对偏移，另含 1-based `line/column`；任意切块下错误码和位置相同 | `tests/errors.rs` |
| 吞吐与状态 | Rust release 热路径为字节状态机和复用缓冲；基准包含完整事件构造，最佳超过 100 MB/s；核心不缓存完整输入或完整图 | `tests/performance.rs`、`artifacts/benchmark-report.json` |

## CLI

```bash
# 以 1 字节块流式读取并输出聚合图 JSON
./target/release/dotstream parse tests/fixtures/complex.dot --chunk-size 1

# 输出有序事件流
./target/release/dotstream parse tests/fixtures/complex.dot \
  --chunk-size 64 --events

# 运行吞吐/内存门禁并写 JSON 报告
./target/release/dotstream bench \
  --bytes 100000000 --chunk-size 65536 --runs 7 \
  --gate 100 --report artifacts/benchmark-report.json --check
```

解析失败时 CLI 退出码为 `2`，stderr 输出形如：

```json
{"ok":false,"error":{"code":"UnterminatedString","message":"quoted string is missing its closing double quote","pos":{"offset":361,"line":11,"column":13}}}
```

`parse` 默认输出的图 JSON 包含：

- `counts`：scope、node occurrence、edge、属性语句和赋值数量；
- `scopes`：子图 ID、父作用域、类型（`root/subgraph/cluster/anonymous`）、名称和起止位置；
- `nodes`：每个显式节点定义 occurrence；重复定义不会被去重或跳过；
- `edges`：每条相邻边，含 `chain`、`link`、`chain_len`、方向、`scope_path`、精确 `source/target`、端口和属性；
- `attribute_statements` 与 `assignments`。

## 库 API

```rust
use dotstream::graph::GraphCollector;
use dotstream::parser::DotParser;

let mut parser = DotParser::new(GraphCollector::default());

for chunk in network_chunks {
    parser.feed(chunk)?;
}

let collector = parser.finish()?;
let graph = collector.graph;
```

也可以直接解析完整字节或切块：

```rust
use dotstream::{parse_bytes, parse_chunks, parse_event_trace, parse_event_chunks};

let graph = parse_bytes(input)?;
let graph = parse_chunks(&chunks)?;
let events = parse_event_trace(input)?;
let chunked_events = parse_event_chunks(&chunk_refs)?;
assert_eq!(events, chunked_events);
```

需要自定义消费方式时实现 `EventSink`；`VecSink` 收集事件，`CountSink` 用于高性能计数。

## 流式与状态边界

- 词法器是逐字节状态机，只保存当前注释、字符串、HTML、运算符或词法 token 的未完成状态。
- 解析器只保留当前声明窗口、token 游标和子图栈；完整声明解析并发布后，已消费 token 会清空或压缩。
- 根图、子图归属和边端点通过确定性的 scope ID/path 与相邻链接展开表达，不依赖重新读取或缓存整份 DOT。
- `GraphCollector` 是显式的结果聚合器；调用者需要保留最终图对象。核心解析路径本身不把“完整图”当作规避增量状态管理的缓存。
- 基准使用 `CountSink`，因此报告中的 `parser_state_high_water` 统计解析器/token/作用域记账状态；RSS 是整个进程的峰值。

## 测试布局

- `tests/semantics.rs`：语法语义、端口、属性、子图、重复节点和笛卡尔展开。
- `tests/chunk_equivalence.rs`：复杂夹具全部二元切点、固定块大小、96 个确定性随机切块和逐字节端口用例。
- `tests/errors.rs`：截断/未闭合/非法端口等错误的绝对位置与切块稳定性。
- `tests/performance.rs`：`#[ignore]` 的 100 MB/s 与 1.5× 状态门禁，可用 `cargo test --release --test performance -- --ignored --nocapture` 单独运行。
- `scripts/acceptance.py`：构建/使用 release CLI，验证 7 种块大小下 JSON 完全一致、事件流一致和错误 JSON 稳定。
- `tests/fixtures/complex.dot`：包含注释、字符串括号、转义、属性表、嵌套子图、匿名块、逗号列表、链和端口的综合夹具。

本项目只做 DOT 语法/事件解析与对象建模，不调用 Graphviz 布局引擎，也不生成图片。

Repository initialized for 20261210.
