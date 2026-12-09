# thriftcompact — Thrift Compact 流式事件解析器

零第三方依赖的 Go 1.21+ 实现，从零解析 Apache Thrift Compact Protocol。解析器面向网络分片到达场景：同一个字节流无论按整块、逐字节、固定小块还是随机切点喂入，字段事件、容器计数、事件顺序和绝对错误偏移都保持一致；所有长度读取都有边界检查，畸形长度不会导致越界。

## 核心保证

- **任意分块等价**：`Feed` / `FeedTo` 维护未消费尾部和显式容器栈；`chunk_test.go` 覆盖整块、逐字节、6 种固定块和 64 个随机种子 × 7 种最大块。
- **完整协议结构**：消息头、字段 delta/显式 ID、布尔值（含字段头携带值和容器内独立布尔）、`byte/i16/i32/i64/double/binary/string/uuid`、`list/set/map/struct` 和多层嵌套。
- **跨包引用**：`schema.go` 提供包限定的 `StructSchema` / `TypeRef` / `MethodSchema` 注册表；`workload.go` 构造 `common.Address`、`user.User`、`catalog.Product`、`order.Item/Order/CreateOrderRequest` 跨包图。
- **未知字段不跳过**：schema 只用于补充名称和类型，不影响线格式解析；测试中的字段 100 不在 schema 中，仍完整发出事件并进入对象树。
- **事件不重复、不乱序**：每个事件有连续 `Seq`；测试校验字段/容器起止配对、栈平衡和二进制值所有权。
- **错误路径稳定**：`ParseError.Code/Offset` 基于拼接流绝对偏移；`malformed_test.go` 覆盖错误协议 ID、版本、消息类型、截断、未知类型、非法布尔、超长 varint、超大长度、深度限制和 OneMessage 尾随字节，并对 250 组随机变异做 panic/越界回归。
- **半结构不外泄**：SAX 事件可同步消费；`TreeCollector` 只在 `Feed` + `Finish` 均成功后返回完整 `MessageObject`，错误时调用方得不到成功对象。
- **性能与状态门限**：正式批量负载 67,118,601 字节、3,077 条多层消息、32 KiB 块，最佳约 `1044 MB/s`，解析器自有状态高水位 `50,528 bytes`，低于 `128 KiB`；证据见 `artifacts/benchmark-report.json`。

## 需求映射

| 题目要求 | 实现位置 | 自动验证 |
| --- | --- | --- |
| Compact 消息头与 varint/zigzag | `parser.go`、`decode.go`、`wire.go` | `protocol_test.go`、`malformed_test.go` |
| 多层容器、计数与嵌套 | `parser.go` 的 `frame` 状态机 | `parser_test.go`、`chunk_test.go` |
| 布尔值特殊编码 | `types.go`、`parser.go` | `protocol_test.go`、`malformed_test.go` |
| 引用类型与跨包字段 | `schema.go`、`workload.go` | `parser_test.go:TestRichMessageObjectTreeAndCrossPackageSchema` |
| 不同分块结果一致 | `recorder.go`、`parser.go` | `chunk_test.go` |
| 畸形长度不越界 | 所有 `decodeVarint` / 固定长度 / 长度前缀检查 | `malformed_test.go`、随机变异测试 |
| 事件重复或乱序失败 | 连续序号和配对校验 | `parser_test.go:TestFeedEventSequenceIsCompleteAndOrdered` |
| 250 MB/s | `benchmark.go`、`cmd/thriftbench` | `resource_test.go:TestThroughputGate250MBps`、`artifacts/benchmark-report.json` |
| 单消息附加状态 < 128 KiB | 值栈、无历史事件缓存、`Parser.MemoryBytes` | `resource_test.go:TestParserStateStaysUnder128KiB` |

## 快速验证

```bash
# gofmt + vet + 全部单元/属性/门限测试
./run_tests.sh

# 完整测试 + 64 MiB 正式性能/内存验收，写入 artifacts/benchmark-report.json
./scripts/check.sh

# Go benchmark（批量吞吐与富事件流）
./benchmarks/bench.sh
```

脚本优先使用 PATH 中的 `go`，找不到时回退 `/home/hj/go/bin/go` 或 `/usr/local/go/bin/go`。当前开发环境为 Go `go1.23.4 linux/amd64`。

## API 示例

### 1. 按 chunk 获取事件

```go
parser := thriftcompact.NewParser(thriftcompact.Config{
    Schema: thriftcompact.RichSchema(), // 可选；不传也能完整解析
})

for _, chunk := range networkChunks {
    events, err := parser.Feed(chunk)
    if err != nil {
        var pe *thriftcompact.ParseError
        if errors.As(err, &pe) {
            fmt.Printf("%s at %d\n", pe.Code, pe.Offset)
        }
        return err
    }
    for _, event := range events {
        switch event.Type {
        case thriftcompact.EventFieldStart:
            fmt.Printf("field %d %s known=%v name=%q\n",
                event.FieldID, event.Field.WireType, event.Field.Known, event.Field.Name)
        case thriftcompact.EventListStart, thriftcompact.EventSetStart, thriftcompact.EventMapStart:
            // event.Container.Count 与 ElementType/KeyType/ValueType 描述容器计数
        case thriftcompact.EventValue:
            // event.Value.Int / Bool / Float / Bytes
        }
    }
}
if err := parser.Finish(); err != nil {
    return err
}
```

`Feed` 返回的事件中，二进制/字符串字节已复制，可安全保留。

### 2. 零拷贝同步回调

```go
parser.FeedTo(chunk, thriftcompact.HandlerFunc(func(event *thriftcompact.Event) {
    // event.Value.Bytes 指向解析器缓冲，仅在本次回调期间有效；
    // 需要保留时必须复制。
    sink.Observe(event)
}))
```

### 3. 直接得到最终对象树

```go
message, err := thriftcompact.DecodeMessage(compactBytes, thriftcompact.RichSchema())
if err != nil {
    return err
}
order := message.Root.Fields[0].Value // order.CreateOrderRequest.order
```

`TreeCollector` 内部按事件维护结构/容器栈；只有解析和 `Finish` 都成功时，`DecodeMessage` 才返回对象。

### 4. 分块等价性 oracle

```go
whole, _ := thriftcompact.RunCanonicalChunked(data, thriftcompact.ChunkConfig{
    Mode: thriftcompact.ChunkWhole,
})
byteByByte, _ := thriftcompact.RunCanonicalChunked(data, thriftcompact.ChunkConfig{
    Mode: thriftcompact.ChunkByte,
})
if whole.Canonical() != byteByByte.Canonical() {
    panic("chunking changed the event trace")
}
```

## CLI 验收

```bash
go run ./cmd/thriftbench \
  -verify \
  -workload bulk \
  -bytes 67108864 \
  -block 32768 \
  -runs 3 \
  -out artifacts/benchmark-report.json
```

`-verify` 会先对富跨包消息执行整块、逐字节、固定块和随机块规范化轨迹比对；随后运行计数 sink 基准并采样 `Parser.MemoryBytes()`。`-workload rich` 可切换到事件密度更高的 483 字节富消息重复流，主要用于开发对照；正式 250 MB/s / 128 KiB 门限使用包含 64 个嵌套记录、集合、映射、布尔和 16 KiB 二进制载荷的批量负载。

## 目录结构

```text
types.go          # 线类型、事件、Handler、Config
errors.go         # 稳定错误码和绝对偏移 ParseError
decode.go         # 非消耗式 LEB128/zigzag 解码与溢出检查
parser.go         # 跨块状态机、显式容器栈、事件发射
frame.go          # Struct/List/Set/Map 帧与内存记账
schema.go         # 包限定跨包 schema 注册表
collector.go      # SAX 事件到最终对象树的收集器
recorder.go       # CanonicalRecorder 与任意分块运行器
wire.go           # 测试/负载用 Compact 编码器
workload.go       # 跨包富消息、重复流和基准报告
bulk.go           # 多层批量吞吐负载
cmd/thriftbench/  # 验证与性能验收 CLI
*_test.go         # 等价性、协议、对象树、畸形、资源和性能测试
run_tests.sh      # gofmt + vet + tests
scripts/check.sh  # 完整测试 + 正式性能报告
benchmarks/bench.sh
artifacts/benchmark-report.json
```

## 范围说明

本项目聚焦 Thrift Compact 线格式的流式事件解析、确定性分块和安全边界，不包含 Thrift IDL 编译器、RPC transport、socket 或服务端逻辑。Schema 是可选的程序内类型描述；没有 schema 或字段未注册时，解析器仍输出完整通用事件树。
