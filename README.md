# mysqlproto — MySQL 客户端协议流解析组件

零第三方依赖的 Go（标准库）实现：把任意切分方式到达的 MySQL 协议字节流，确定性地解析为握手、命令、结果集（列 + 行）、EOF/OK/ERR、多包载荷与序列号事件。组件面向“逐字节 / 随机块 / 整块”三种喂入方式做了等价性保证，并把每连接解析器自身的额外内存压到百字节量级，吞吐在本机实测超过 1.3 GB/s（流式计数 sink），带 CRC32 全字节摘要的保守管线也超过 400–540 MB/s。

- 语言/运行时：Go ≥ 1.21（开发与实测使用 `go1.23.4 linux/amd64`），仅标准库。
- 入口：`./run_tests.sh`（gofmt + vet + 17 个测试 + 验收/基准 CLI）；`make test` / `make accept`。
- 结构化证据：`artifacts/acceptance-report.json`、`artifacts/benchmark-report.json`（由 `cmd/mysqlbench` 生成）。

## 需求映射

| 题目要求 | 实现位置 | 自动验证 / 实测 |
| --- | --- | --- |
| 支持握手（HandshakeV10 / HandshakeResponse41） | `messages.go:decodeHandshakeV10`、`decodeHandshakeResponse41`；`parser.go` 的 `PhaseHandshake/PhaseAuth` 状态 | `TestFullSessionRoundTripAndChunkInvariance`、`examples/quickstart` |
| 支持命令（COM_QUERY/COM_PING/COM_QUIT 等 30+ 命令码） | `wire.go` 命令常量表；`messages.go:decodeCommand`；`parser.go` `PhaseReady` | `TestFullSessionRoundTripAndChunkInvariance`、`TestCommandOKCyclesResetSequence` |
| 支持结果集：列计数 → 有序列定义 → 列终止符 → 行 → 行终止符 | `parser.go` `PhaseColumns/PhaseRows`；`messages.go:decodeColumnDef`；`row.go` 增量行解码 | `TestResultSetEOFStateTransitions`、`TestResultSetDeprecateEOFOKTerminators` |
| EOF 前后状态（列 EOF 前是列定义，后是行；行 EOF 后回到命令边界） | `parser.go` `Phase` 状态机与 `OnStateChange`；`TermColumns/TermRows/TermResponse/TermAuth` | `TestResultSetEOFStateTransitions` 断言状态跳转偏移与 EOF 事件位置一致 |
| 多包载荷（`0xFFFFFF` 满块续传、整倍数末尾空包）不截断 | `parser.go` 分帧状态机 + `cont` 逻辑；`builder.go:WriteLogical` | `TestMultiPacketLargePayloadReassembly`（约 16 MiB+5000 字节逐字节比对）、`TestMultiPacketExactBoundaryEmptyTerminator`（满块 + 空终止包） |
| 序列号（uint8 回卷 255→0）不错配 | `parser.go:checkSequence` 全程 `&0xff` 模运算；边界 `resetSequenceAtBoundary` | `TestSequenceWraparoundNoMismatch`（300 行跨越回卷，断言出现 255 后紧接 0） |
| 不接受重复包 | `checkSequence` 对与上一序号相同的包返回 `CodeDuplicate`，错误偏移为重复包头 | `TestDuplicatePacketRejectedWithStableOffset`（三种喂入方式错误偏移完全相同） |
| 逐字节 / 随机块 / 整块结果一致：包边界、列、行状态、错误位置 | `recorder.go:Canonical` 规范化轨迹 + `RunChunkedPhase`；测试用多组固定随机种子 | 几乎所有测试都经 `assertChunkInvariance(RS)` 对比三种喂入的 `Canonical`；`TestDigestStableAcrossChunking` 在 2 万行上对比 CRC |
| 错误位置一致（绝对流偏移，与分块无关） | `errors.go:Error{Code,Offset,Seq}`；偏移由 `Parser.pos` 按绝对字节计算 | `TestTruncationErrorPositionsStable`（9 种切点 × 3 种喂入）、`TestSemanticErrorPositionStableAcrossChunking`、重复/错序测试 |
| 列顺序必须保持；行数正确但列换序判失败 | 列按线序 append 到 `cols` 并以同序驱动行解码；`Canonical` 记录列序 | `TestColumnOrderIsPreservedAndDetectable`（zebra,alpha,mid 不被重排；换序流的 Canonical 不同） |
| 吞吐 ≥ 500 MB/s | 零拷贝字段快路径 `RowFieldHandler` + 紧解析 `parseRowContiguous` + 复用解码器 | `cmd/mysqlbench`：200 万行 / 134.7 MiB、64 KiB 块、best-of-3 实测约 **1.36–1.57 GB/s**；`go test -bench` 约 540 MB/s（带 CRC32 全字节） |
| 单连接额外内存 ≤ 64 KB | 分帧只有 4 字节头组装；行解码复用、不缓存历史行；`Parser.MemoryBytes()` 记账 | `TestParserRetainsNoRowsAndBoundedState`（5000 行逐块采样 < 64 KiB）；验收 CLI 在 200 万行流上测得解析器保留状态高水位 **132 字节** |
| 不缓存历史行 | 行事件同步投递；`Recorder` 仅为测试/示例显式留存；`CountHandler`/`DigestHandler` 零留存 | 代码中 Parser 不保存任何 `Row`；`TestParserRetainsNoRowsAndBoundedState` 断言 Parser 内存 |

## 快速运行

```bash
# 完整验证：gofmt + vet + 17 个测试 + 验收/基准 CLI（生成 artifacts/*.json）
./run_tests.sh

# 或分步
export PATH=/home/hj/go/bin:$PATH   # 若系统 PATH 没有 go，脚本会自动回退到 ~/go/bin/go
go test -count=1 -v ./...
go test -run='^$' -bench=. -benchtime=3s .
go run ./cmd/mysqlbench -accept -rows 2000000 -block 65536
go run ./examples/quickstart
```

`run_tests.sh` 不依赖网络与第三方模块（`go.mod` 无 require）。验收 CLI 退出码非 0 表示门限失败；报告写入 `artifacts/acceptance-report.json` 与 `artifacts/benchmark-report.json`。

## 核心 API

```go
rec := mysqlproto.NewRecorder()                 // 可选：完整记录事件（测试/离线分析）
p := mysqlproto.NewParser(mysqlproto.Config{
    Handler:      rec,                          // 实现 mysqlproto.Handler 的事件接收器
    OnWirePacket: rec.recordBound,              // 可选：每个线包边界回调（用于包边界比对）
    InitialPhase: mysqlproto.PhaseHandshake,     // 默认：从 HandshakeV10 开始的完整会话
    // InitialPhase: mysqlproto.PhaseCommandResponse, // 纯服务端结果集捕获（列计数开头）
})
for _, chunk := range chunks {                 // chunk 可以是 1 字节或任意大小
    if err := p.Feed(chunk); err != nil {      // *mysqlproto.Error 带 Code/Offset/Seq
        var pe *mysqlproto.Error
        if errors.As(err, &pe) { /* pe.Offset 为绝对流偏移 */ }
        break
    }
}
if err := p.Finish(); err != nil { /* 截断：CodeTruncated + 偏移 */ }

fmt.Println(p.Phase())                          // 当前会话阶段
fmt.Println(p.MemoryBytes())                    // 解析器自有的可复用缓冲容量记账
```

高性能消费方可以实现可选的 `RowFieldHandler`（`OnRowBegin/OnRowField/OnRowEnd`），解析器会走零拷贝字段视图快路径——`data` 仅在回调期间有效，适合做计数、校验和、转发；需要长期持有行时用 `Handler.OnRow(*Row)`，解析器会把字段复制为自有字节。`CountHandler` 与 `DigestHandler`（CRC32、顺序敏感）是两个现成的零留存 sink。

测试/等价性工具：

```go
// 同一字节流的三种喂入方式；Canonical() 包含包边界、状态跳转、列序、
// 有序行、EOF/OK/ERR 与最终错误（代码+绝对偏移），可直接字符串比对。
rec, err := mysqlproto.RunChunked(data, mysqlproto.ChunkWhole, 0, 0)
rec, err = mysqlproto.RunChunked(data, mysqlproto.ChunkByte, 0, 0)
rec, err = mysqlproto.RunChunked(data, mysqlproto.ChunkRandom, seed, maxBlock)
_ = rec.Canonical()
```

构造协议流（也是可执行的协议规格）：`NewWireBuilder` + `WritePacket/WriteLogical`、`BuildHandshakePayload`、`BuildHandshakeResponsePayload`、`BuildCommandPayload`、`BuildColumnDefPayload`、`BuildEOFPayload`、`BuildOKPayload`、`BuildErrPayload`、`BuildRowPayload`，以及高层 `BuildResultSetBytes`、`BuildFullSessionBytes`、`BuildThroughputStream`；故障注入 `DuplicatePacketAfter`、`FlipSequenceByte`、`TruncateTo`。

## 架构与状态机

数据流：`Feed([]byte)` → 低层分帧状态机（`frHeader` 组装 4 字节头；`frPayload` 直接把载荷切片交给会话层，不整体缓存）→ 序列号校验（模 256、重复检测、边界复位）→ 逻辑消息重组（`length==0xFFFFFF` 视为满块续传；整倍数时等待空包结束）→ 会话 FSM 按阶段解码语义消息 → `Handler` 事件 / 流式字段回调。

会话阶段：

```
PhaseHandshake ──HandshakeV10──▶ PhaseAuth ──HandshakeResponse41──▶ PhaseAuth
     │                              └──OK/ERR/AuthSwitch(seq2)──▶ PhaseReady
     │（非握手首包自动按结果集/响应捕获路由）
PhaseReady ──Command(seq 重置 0)──▶ PhaseCommandResponse
PhaseCommandResponse ──列计数 N──▶ PhaseColumns
PhaseColumns ──N×ColumnDef──▶ 列终止符(EOF 或 DEPRECATE_EOF 的 OK)──▶ PhaseRows
PhaseRows ──Row*──▶ 行终止符(EOF/OK；0x00 首字节用列定义严格反解消歧)──▶ PhaseReady（序号复位 0）
PhaseReady ──COM_QUIT──▶ PhaseClosed
```

EOF 消歧遵循线协议上下文：经典 EOF 为 `0xFE` + 固定 5 字节（标记 + warning + status）；`0xFE` 前缀的长度编码整数至少需要 9 字节，因此长度 ≤ 9 的 `0xFE` 包不可能是合法行。启用 `CLIENT_DEPRECATE_EOF` 时列/行终止符是 OK 包；对“首字段为空串导致行也以 `0x00` 开头”的歧义，用已知列序对整包做严格行解码（恰好 N 列且字节耗尽）来区分行与 OK 终止符。

错误模型：所有解析错误都是 `*Error{Code, Offset, Seq, Msg}`，`Offset` 是相对输入流起点的绝对字节偏移（包头位置），由累计消费位置计算，因此与 `Feed` 分块无关。错误码：`sequence_mismatch`、`duplicate_packet`、`truncated_stream`、`protocol_violation`、`invalid_phase`、`resource_limit`。语义层一旦出错立即中止本次解析并锁定错误，不会用后续包覆盖错误位置。

## 性能与内存实测

环境：AMD Ryzen 7 9700X（16 核，容器内与其他并行任务共享）、Go `go1.23.4 linux/amd64`、`CGO` 无关（纯标准库）。负载：`BuildThroughputStream(2_000_000)`，8 列（含 NULL/空串/多种长度编码），流大小 141,270,609 字节（134.73 MiB），每包一行。

| 指标 | 数值 | 门限 | 来源 |
| --- | --- | --- | --- |
| 解析吞吐（`CountHandler` 流式字段 sink，64 KiB 块，best-of-3） | 约 1356–1567 MB/s（多次运行） | ≥ 500 MB/s | `artifacts/acceptance-report.json`、`run_tests.sh` 日志 |
| 带 CRC32 顺序摘要的端到端管线 | 约 416–543 MB/s（whole/random 随机器负载波动） | 信息项（非门限） | 同上；摘要在 whole 与随机分块下均为 `8c14bd0d` |
| 每连接解析器保留状态高水位（逐 chunk 采样 `MemoryBytes`） | 132 字节 | ≤ 64 KiB（65536 字节） | `artifacts/acceptance-report.json` `parser_memory_high_water_bytes` |
| 大规模分块一致性 | 200 万行流 Whole vs 随机块（1–4096）CRC 相同、行数相同 | 必须一致 | 验收门 `digest_chunk_equivalent` |
| 单元/属性测试 | 17 个测试全部通过，含 16 MiB 级跨包重组 | — | `go test -count=1 ./...` |

`go test -bench`（20 万行、`BenchmarkParseChunked64K`）在引入零拷贝快路径后从约 224 MB/s（全物化 `OnRow` + 逐字段拷贝）提升到约 540 MB/s（CRC sink），且每 op 分配从约 389 万次降到数百次（快路径几乎无逐行分配）。物化 `Handler.OnRow` 路径保留完整 `[]Row` 语义与自有字节拷贝，适合需要直接持有行的调用方；高性能转发/校验场景应实现 `RowFieldHandler`。

内存模型的诚实说明：解析器自身的长期状态是 4 字节头组装、当前结果集的有序列定义（schema，非历史行）、复用的行解码器与少量缓冲；行数据不被 Parser 缓存。`MemoryBytes()` 统计这些可复用缓冲容量，200 万行 workload 下高水位 132 字节。控制消息（握手/命令/列定义/EOF/OK/ERR）在一个可配置（默认 1 MiB）的聚合缓冲内解码；当单个字段跨越多个 `Feed` 块且走物化/增量路径时，该字段会在当前行解码器内组装为完整值再交付——这是 `Row/Field` 完整值契约的固有代价；`RowFieldHandler` 的字段视图在常见单块情形为零拷贝，跨块字段仍按完整字段投递。题目要求的“跨包载荷不截断”由 16 MiB 级真实 `0xFFFFFF` 分裂测试逐字节保证。

## 目录结构

```
go.mod                  模块 mysqlproto（无第三方依赖）
errors.go               错误码与 *Error（绝对偏移）
wire.go                 MySQL 常量、命令/类型/能力位、有界小端读取器与长度编码
messages.go             Handshake/Response/Command/ColumnDef/EOF/OK/ERR/Row 解码
row.go                  增量行解码器（跨 chunk、零拷贝快路径 + 严格连续解码）
parser.go               Feed/Finish 分帧状态机、序列号、会话 FSM、Handler 接口
recorder.go             Recorder 事件记录、Canonical 等价轨迹、三种分块运行器
digest.go               CRC32 顺序摘要 sink（RowFieldHandler）
sinks.go                CountHandler 零留存计数 sink
builder.go              参考线协议编码器 + 故障注入
gen.go                  结果集/完整会话/吞吐流生成器
bench_test.go           go test 基准
*_test.go               17 个测试（含分块等价、回卷、重复、截断、跨包）
cmd/mysqlbench/main.go  验收/基准 CLI，输出 artifacts/*.json
examples/quickstart     最小用法示例
run_tests.sh / Makefile / benchmarks/bench.sh
artifacts/               acceptance-report.json / benchmark-report.json（实测产物）
```

## 复现与环境备注

- 纯 Go 标准库，`GOOS=linux` 下 `go build ./...`、`go vet ./...`、`go test ./...` 均可离线运行；容器内没有系统 `gcc` 也不影响（不使用 cgo）。
- 测试中的随机分块均使用固定种子，结果可复现；验收 CLI 的 CRC 摘要对同一流恒定（多次运行均为 `8c14bd0d`）。
- 若在受限 PATH 中运行 `run_tests.sh`，脚本会依次尝试 `PATH` 中的 `go`、`$HOME/go/bin/go`、`/home/hj/go/bin/go`、`/usr/local/go/bin/go`。
