# AMQP 0-9-1 流式帧解析器

零第三方依赖的 Go 实现，面向跨网络包到达的 AMQP 0-9-1 帧流。解析器按帧边界读取 `method`、`content-header`、`body`、`heartbeat` 与异常 `frame-end`，并按 channel 维护内容头和分段 body 的重组状态。

核心保证：

- 任意 `Feed()` 分片（1 字节、随机切点、整块）产生相同的帧类型、channel、方法参数、内容长度、事件顺序和错误绝对偏移。
- 帧边界只由帧头中的长度和 `0xCE` frame-end 决定；半包留在全局流式缓冲中，不会按 channel 合并跨包半帧。
- 一个 channel 的坏帧只记录到该 channel 并标记其交换失败；解析器继续按声明长度重同步，其他 channel 的消息仍可完整交付。
- 心跳是一等事件，不会为了吞吐被跳过或丢弃。
- 核心解析器不累积消息 body；body 帧通过事件/handler 同步交付，可选 `MessageCollector` 才按消息组装。
- 本机 256 MiB 级工作负载最佳吞吐约 `6504 MiB/s`，包含待完成帧记账的单 channel 高水位状态为 `16697 bytes`，低于 `128 KiB`。

## 需求映射

| 题目要求 | 实现位置 | 自动验证 |
| --- | --- | --- |
| 方法帧、内容头、分段 body、心跳 | `parser.go` 的 `dispatchValidFrame`；`method.go`；`content.go` | `parser_test.go`、`codec_test.go`、`resource_test.go` |
| 跨包后帧类型、channel、方法参数、内容长度一致 | 全局绝对偏移缓冲 + `CanonicalEvents` 轨迹 | `TestRichStreamChunkingMatchesWholeParse`，覆盖固定切点和 50 组随机分片 |
| 错误位置与整块解析一致 | `ParseError.Offset` 为拼接流绝对偏移；解码器保留 `baseOffset` | `TestBadFrameEnd...`、`TestTruncatedFrameErrorOffsetIsChunkIndependent`、`TestUnknownFrameTypeErrorPosition` |
| 一个 channel 坏帧不污染其他 channel | `Parser.channels map[uint16]*ChannelState`；错误写入对应 `ChannelState`，处理循环不中止 | `TestBadFrameEndOnMethodIsChannelLocalAndChunkStable`、`TestBadFrameEndOnBodyLeavesOtherChannelsComplete` |
| 异常 frame-end | 校验期望位置的 `0xCE`；错误后按 `7 + size + 1` 跳过整帧 | 上述两个坏 frame-end 测试 |
| 多等待一个完整帧 | 帧头 7 字节和完整 payload/marker 未齐时不产出事件 | `TestPartialFrameWaitsForCompleteFrame` |
| 不跨 channel 合并半帧 | 只有一个当前帧缓冲；channel 状态只维护内容序列，不维护线帧半片 | 所有一字节/随机分片等价测试 |
| 不丢弃心跳换速度 | `EventHeartbeat` 与计数；基准校验心跳数量 | `TestHeartbeatFramesAreAlwaysObserved`；基准报告 `heartbeats=1024` |
| 最终消息完整但坏 channel 交换判失败 | `MessageCollector` 组装健康 channel；`ChannelStats.Failed/FirstError` 保持失败粘滞 | 两个隔离测试同时断言消息体和 channel 状态 |
| 吞吐 `250 MB/s` | 编译型 Go、批量 `binary` 解码、body 零拷贝 handler、复用缓冲 | `TestThroughputGate250MBps`；`cmd/amqpbench` 与 `artifacts/benchmark-report.json` |
| 单 channel 状态 ≤ `128 KB` | 不缓存历史 body；只保留元数据、属性表和当前帧记账；`MaxChannelMemoryBytes` | `TestChannelStateStaysUnder128KiB`；基准高水位报告 |

## 快速验证

```bash
# 格式化、vet、全部单元测试（不依赖第三方模块）
./run_tests.sh

# 完整检查 + 256 MiB 级验收基准，写入 artifacts/benchmark-report.json
./scripts/check.sh

# 只运行性能基准
bash benchmarks/bench.sh

# 常用 Go 命令
go test -count=1 ./...
go test -race -count=1 ./...
go test -run='^$' -bench=BenchmarkMultiplexedWorkload -benchtime=1s .
```

`scripts/check.sh` 会优先使用 PATH 中的 `go`，找不到时回退到 `/home/hj/go/bin/go` 或 `/usr/local/go/bin/go`。

## 为什么使用 Go

题目同时要求持续吞吐、严格 per-channel 内存和跨包确定性。Go 标准库即可提供编译型性能、精确的大端解码和简单的内存记账，无需第三方依赖、C 扩展或额外运行时；当前环境已安装 Go 1.23.4。

## API 示例

### 1. 按 chunk 获取完整帧事件

```go
package main

import (
	"fmt"

	"amqpframe"
)

func parseChunks(chunks [][]byte) error {
	parser := amqpframe.NewParser()

	for _, chunk := range chunks {
		for _, event := range parser.Feed(chunk) {
			switch event.Type {
			case amqpframe.EventMethod:
				fmt.Printf("channel=%d method=%s args=%x\n",
					event.Channel, event.Method.Name, event.Method.Arguments)
			case amqpframe.EventContentHeader:
				fmt.Printf("channel=%d class=%d bodySize=%d\n",
					event.Channel, event.ContentHeader.ClassID, event.ContentHeader.BodySize)
			case amqpframe.EventBody:
				// Feed 返回的 Event.Body 已复制，可安全保留。
				fmt.Printf("channel=%d body frame=%d bytes offset=%d\n",
					event.Channel, len(event.Body), event.Offset)
			case amqpframe.EventHeartbeat:
				fmt.Printf("heartbeat at %d\n", event.Offset)
			case amqpframe.EventMessageComplete:
				fmt.Printf("channel=%d message complete bodySize=%d\n",
					event.Channel, event.Message.BodySize)
			case amqpframe.EventError:
				return event.Error
			}
		}
	}

	return parser.Finish()
}
```

`Feed` 为了让返回事件脱离解析器缓冲，会复制 body；需要最高吞吐时使用 `FeedTo` 和同步 handler，body slice 仅在回调期间有效。

### 2. 流式组装完整消息

```go
parser := amqpframe.NewParser()
collector := amqpframe.NewMessageCollector()

for _, chunk := range networkChunks {
	parser.FeedTo(chunk, collector)
}
if err := parser.Finish(); err != nil {
	return err
}

for _, message := range collector.Messages {
	fmt.Printf("channel=%d body=%d bytes contentType=%q\n",
		message.Channel, len(message.Body), message.Header.Properties.ContentType)
}
```

`MessageCollector` 是可选应用层组装器；解析器自身不会把大消息的所有 body 保存在 channel 状态中。

### 3. 查询 channel 交换状态

```go
stats, ok := parser.ChannelStats(2)
if ok && stats.Failed {
	// 该 channel 曾出现坏帧或协议序列错误；其他 channel 的 stats 仍独立。
	fmt.Println(stats.FirstError)
}

maxState := parser.MaxChannelMemoryBytes()
allErrors := parser.Errors()
_ = maxState
_ = allErrors
```

错误类型为 `*amqpframe.ParseError`，包含 `Code`、`Offset`、`FrameStart`、`Channel`、`Field`、`Expected` 和 `Actual`。

## 协议覆盖

- 帧头：`type(u8)`、`channel(u16)`、`size(u32)`；帧尾 `0xCE`。
- 帧类型：
  - `1` method：解码 `class-id/method-id`，内置 connection、channel、exchange、queue、basic、confirm、tx 常用方法签名；未知方法保留完整原始参数。
  - `2` content header：`class-id`、`weight`、`body-size(u64)`、flags 和 14 个 AMQP 0-9-1 属性，包括 field table。
  - `3` body：按 content header 的 `body-size` 计数分段；达到声明长度时产生 message-complete。
  - `4` heartbeat：要求 channel 0、空 payload，并输出心跳事件。
- AMQP 字段类型：boolean、有/无符号 8/16/32/64 位整数、float32/float64、decimal、short/long string、timestamp、table、array、void；嵌套 table/array 错误带绝对偏移。
- 测试用 `wire.go` 的编码器构造合法流和畸形流，不依赖外部 AMQP 库或网络服务。

## 隔离与恢复语义

- 正常帧尾错误：错误偏移指向期望的 `0xCE` 位置；记录后按帧头声明长度跳到下一帧边界。
- 方法/属性解码错误：错误偏移指向 payload 内首个无法解析的字节；该 channel 标记失败，帧边界仍正常消费。
- body 超过 content header 声明长度：在 frame-end 位置报告 `body_length_mismatch`，发出已收到的 body 事件和错误，清除当前内容序列。
- body 前没有 content header、心跳格式错误、未知帧类型、EOF 截断均有独立错误码。
- `ChannelStats.Failed` 是粘滞状态：即使同一 channel 后续帧继续被解析，或其他 channel 的最终消息完整，该 channel 交换仍判定失败。

## 性能与资源实测

`artifacts/benchmark-report.json` 由以下默认工作负载生成：

- 16 个 channel，每 channel 16 条消息，每条声明 `1 MiB` body。
- body 帧 payload `16 KiB`，共 `16384` 个 body 帧、`256` 个 method/content-header 对、`1024` 个心跳。
- 线上字节数 `268613184`（约 `256.13 MiB`），输入 chunk `64 KiB`，每轮新建解析器并运行 3 次。
- 最终报告：最佳 `6424.56 MiB/s`，中位 `4802.30 MiB/s`（首轮受缓存/调度影响为 `1227.72 MiB/s`），最高单 channel 记账状态 `16697 bytes`，`passed=true`。
- `go test` 的 64 MiB 门限测试在本机记录约 `2382 MiB/s`；`go test -bench` 的 4 MiB 多 channel 基准约 `9305 MB/s`（Go `b.SetBytes` 口径）。

这些数字是当前容器和 CPU 上的复现结果；目标机器可用 `./scripts/check.sh` 重新测量。基准路径使用 `FeedTo` + 计数 handler，包含每 chunk 的 channel 内存采样，不把负载生成时间计入解析耗时。

## 目录结构

```text
go.mod                    # 零第三方依赖 Go module
error.go                  # 带绝对偏移的 ParseError 和错误码
model.go                  # 帧、事件、AMQP Value/Table/Method/Content 模型
wire.go                   # 帧与 AMQP 值/属性/表编码器
value.go                  # 带绝对偏移的 AMQP 字段/table/array 读取器
method.go                 # 常用 AMQP 0-9-1 方法签名与参数解码
content.go                # content header 与属性解码
parser.go                 # 跨包状态机、channel 隔离、错误恢复、内存记账
recorder.go               # MessageCollector 与 CanonicalEvents 等价轨迹
workload.go               # 确定性多 channel 性能/测试工作负载
cmd/amqpbench/main.go     # 250 MB/s / 128 KiB 验收 CLI 与 JSON 报告
*_test.go                 # 等价性、协议编解码、隔离、偏移、内存和吞吐测试
run_tests.sh              # gofmt + vet + tests
scripts/check.sh          # 测试 + 正式基准验收
benchmarks/bench.sh       # 基准入口
artifacts/benchmark-report.json
```

## 范围说明

本项目聚焦 AMQP 0-9-1 帧层和内容分段重组，不实现 TCP/socket、AMQP 握手协议头、连接调优协商、QoS/ACK 状态机、队列存储或 broker 路由。方法参数和内容属性会被解码并保留；上层可基于 `MethodFrame`、`MessageCollector` 和 channel 状态实现实际交换逻辑。
