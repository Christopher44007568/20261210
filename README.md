# mimeflow：从零实现的 MIME 传输解码流

`mimeflow` 是无第三方依赖的 Go 1.23 库与 CLI，用同一个增量状态机处理整块输入、任意随机分块和逐字节输入。核心目标是分块方式不改变最终字节、头部顺序、邮件边界和错误偏移。

## 覆盖范围

- **头部与折行**：按原始顺序输出 `Name: Value`；支持 CRLF/LF 行结束和以空格或 Tab 开始的折叠续行。
- **Base64**：支持标准字母表、CRLF/LF 折行、76 列折行和合法 `=`/`==` 填充；拒绝非法符号、过早填充、填充后残留数据、缺尾填充和未完成量子。
- **Quoted-Printable**：支持 `=XX` 十六进制转义、`=\r\n` 与 `=\n` 软换行、硬换行字节保留；拒绝非法十六进制、非法裸 `=` 和 EOF 时未完成的转义单元。
- **连续邮件**：支持 mbox 风格 `From ` 信封分隔；Base64 流可在量子完整且下一行是合法头部时重同步到下一封邮件；也提供显式头部重同步模式。
- **错误一致性**：所有错误都是 `*mimeflow.Error`，带全局绝对偏移、消息序号、错误类别和单元起点；截断单元只在 `Finish` 时报告一次。
- **流式资源**：`RunReader` 使用固定 64 KiB 读取缓冲；解码器只保存当前 4 字符 Base64 量子或 QP 转义状态，不缓存整封邮件或整个输入。

## 边界模式

裸拼接的 QP 正文可能包含形似 `Subject: ...` 的行，通用字节流无法在数学上无歧义判断边界。默认 `BoundaryAuto` 采用保守的小候选块确认：

- 始终识别 mbox `From ` 信封分隔。
- Base64 在量子完整时遇到合法 `Name:` 行，可立即判定下一封邮件，因为 `:` 不是合法 Base64 符号。
- QP/identity 遇到头部形状行时先暂存该候选块；后续行继续构成合法头部块并遇到空行，才提交消息边界；若下一行不是头部或折叠续行，则把候选行按原顺序回滚给正文解码器，不会吞字节或误切。

另外提供显式模式：

- `BoundaryMBox`：只按 mbox `From ` 行切分，适合标准 mbox 连续邮件。
- `BoundaryHeader`：把任何合法 `Name:` 行立即视为下一封邮件起点，适合输入格式已由调用方保证的场景。

## 库用法

```go
package main

import (
	"errors"
	"fmt"

	"mimeflow"
)

func main() {
	raw := []byte("From: a@example.com\r\n" +
		"Content-Transfer-Encoding: base64\r\n\r\n" +
		"Zm9v\r\n")

	report, err := mimeflow.DecodeBytes(raw)
	if err != nil {
		var decodeErr *mimeflow.Error
		if errors.As(err, &decodeErr) {
			fmt.Printf("%s at %d: %s\n", decodeErr.Kind, decodeErr.Offset, decodeErr.Detail)
		}
		panic(err)
	}

	for _, message := range report.Messages {
		for _, header := range message.Headers {
			fmt.Printf("%s: %s\n", header.Name, header.Value)
		}
		fmt.Printf("body=%q\n", message.Body)
	}
}
```

需要真正的拉流/回调路径时：

```go
err := mimeflow.RunReader(os.Stdin, func(event mimeflow.Event) {
	switch event.Kind {
	case mimeflow.EventHeader:
		fmt.Fprintf(os.Stderr, "%s: %s\n", event.Header.Name, event.Header.Value)
	case mimeflow.EventBody:
		_, _ = output.Write(event.Data) // event.Data 仅在回调期间有效
	case mimeflow.EventMessageEnd:
		fmt.Fprintf(os.Stderr, "message %d ends at %d\n", event.Message, event.Offset)
	}
}, mimeflow.WithBoundary(mimeflow.BoundaryAuto))
```

也可以直接驱动 `Engine.Feed(chunk, emit)` 和 `Engine.Finish(emit)`，这也是所有分块差分测试使用的同一引擎。

## CLI

```bash
# 解码为 message-000.headers.json 与 message-000.body.bin
go run ./cmd/mimeflow decode --input input.mbox --out out --boundary mbox

# 输出 JSON Lines；Body 片段使用 base64 字段
go run ./cmd/mimeflow events --input concat.eml --boundary auto

# 256 MiB 吞吐基准
go run ./cmd/mimeflow bench --bytes 268435456 --encoding base64
```

当前环境的 `go` 不在默认 PATH 时，可使用 `/home/hj/go/bin/go`，或运行会自动探测该路径的脚本。

## 验证

```bash
./scripts/check.sh
./scripts/bench.sh

# 只跑差分与属性测试
PATH=/home/hj/go/bin:$PATH GOTOOLCHAIN=local go test ./... -count=1

# 基准
PATH=/home/hj/go/bin:$PATH GOTOOLCHAIN=local \
  go test . -run '^$' \
  -bench 'Benchmark(Base6464KiBChunks|QuotedPrintable64KiBChunks)' \
  -benchtime=2s -benchmem
```

测试包含：

- Base64/QP 标准向量、折行、软换行和随机二进制等价性（分别对照 Go 标准库 Base64 与 QP Writer）。
- 1 字节、固定小块、随机块与整块输入的 `Report` 和事件序列 `DeepEqual`。
- 头部顺序、折叠值、多邮件边界和全局偏移不变性。
- QP 候选头块确认，以及头部形状正文行的回滚不丢字节、不误切。
- 非法填充、缺尾填充、坏 QP 转义、坏头部等 11 类错误在 1–25 字节分块及 30 组随机分块下的类别与偏移一致性。
- 截断单元重复 `Finish` 只返回同一错误。
- 2 万行逐字节喂入后的工作集容量检查。

## 性能与内存

在本机 AMD Ryzen 7 9700X、Go 1.23.4、64 KiB 分块下，`./scripts/bench.sh` 生成的 `artifacts/benchmark_report.json` 记录：

- 64 MiB Go 引擎基准：Base64 约 **756 MiB/s**，Quoted-Printable 约 **832 MiB/s**；每完整流约 22 次小分配。
- 256 MiB CLI 端到端基准：Base64 约 **758 MB/s**（十进制，723 MiB/s），QP 约 **598 MB/s**（十进制，570 MiB/s）。

这些数值均高于 300 MB/s 验收线。逐字节调用 `Feed([]byte{...})` 的 1 MiB 极端分块路径约 187 MB/s，瓶颈是百万次 API 调用与逐行缓冲，不是解码算法；正确性测试覆盖该模式，性能验收使用实际流式读取的 64 KiB 块。

`RunReader` 的输入窗口为 64 KiB；核心编解码状态为固定小数组，当前行/输出暂存随 MIME 常规行宽（Base64 76 列、QP 折行）保持在百字节级。
