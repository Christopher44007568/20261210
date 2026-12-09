# gRPC-Web Response Stream Framer

面向空白 Python 项目的增量式 gRPC-Web 响应流解析器，覆盖：

- `application/grpc-web+proto` 二进制帧与 `application/grpc-web-text+proto` base64 文本帧。
- 多个 data message、空消息、消息顺序和帧边界。
- gzip、zlib、raw-deflate 压缩消息的流式解压与内容校验。
- 末尾 `0x80` trailer frame（含合法的 `0x81` 压缩 trailer）、`grpc-status`、`grpc-message` 和重复 metadata。
- 任意网络切块下的半帧、半 header、半 payload、异常长度、非法帧头、坏 base64、坏压缩和 trailer 后多余字节。
- 整块解析与逐块解析使用同一状态机，消息索引、内容、trailer、状态码和错误偏移保持一致。

实现仅使用 Python 标准库，要求 Python 3.10+。

## 快速使用

```python
from grpc_web_framer import parse_grpc_web_response

result = parse_grpc_web_response(response_bytes)

for message in result.messages:
    print(message.index, message.frame_offset, message.content)

print(result.trailer.status_code)
print(result.trailer.metadata)
```

需要按网络包增量输入时：

```python
from grpc_web_framer import GrpcWebFramer, GrpcWebMessage

framer = GrpcWebFramer(encoding="binary")  # 或 "text" / "auto"；也可传 content_type
messages = []

for chunk in network_chunks:
    for event in framer.feed(chunk):
        if isinstance(event, GrpcWebMessage):
            messages.append(event)

trailer = framer.finish()
assert trailer.status_code == 0
```

也可以直接传 HTTP 内容类型：`GrpcWebFramer(content_type="application/grpc-web-text+proto")`。

`feed()` 在完整帧到达时返回 `GrpcWebMessage` 或 `GrpcWebTrailer`；`finish()` 负责确认 EOF、完整 trailer 和 `grpc-status`。trailer 缺失或不完整时会抛出 `MissingGrpcWebTrailerError` / `IncompleteGrpcWebStreamError`，不会把流标记为成功。压缩或 base64 错误同样抛出异常，不会用空消息替代。

## 错误偏移

所有错误都携带结构化字段：

- `offset`：解码后的 gRPC-Web 字节流偏移；帧头错误通常是帧起点，trailer 行错误是对应 header 行起点。
- `raw_offset`：text 模式下原始 base64 输入的字节位置（若错误发生在 base64 解码层）。
- `reason`：稳定的机器可读错误原因，如 `incomplete_payload`、`missing_trailer`、`invalid_grpc_status`、`decompression_failed`。

同一份数据无论一次性传入还是按 1 字节、固定块或随机块传入，都会得到相同的消息序列和等价错误偏移。测试显式覆盖了 1–64 字节固定切块和随机切块。

## 命令行

```bash
python3 -m grpc_web_framer.cli response.bin --chunk-size 65536
python3 -m grpc_web_framer.cli response.txt --encoding text --chunk-size 4096
python3 -m grpc_web_framer.cli response.bin --write-messages-dir /tmp/messages
```

## 测试与基准

```bash
python3 -m unittest discover -s tests -v
./scripts/run_checks.sh

python3 benchmarks/bench_throughput.py \
  --total-mb 128 --message-size 16384 --chunk-size 4096 --verify --require-mb-s 300
python3 benchmarks/bench_throughput.py --total-mb 128 --text --message-size 16384
python3 benchmarks/bench_throughput.py --total-mb 128 --compress --verify
```

在当前 Ubuntu/Python 3.12 容器中，`scripts/run_checks.sh` 的 32 MiB 二进制基准（16 KiB 消息、4 KiB 输入块、逐消息校验）实测约 2.4 GB/s，高于 300 MB/s 目标。基准脚本会输出实际 MB/s；不同机器应自行运行确认。

解析器不缓存整个响应：跨 `feed()` 只保留不足 5 字节的 header carry、当前帧已接收部分的累积内容和解压状态；完整消息作为事件返回后即由调用方持有。测试消息均为有界小帧，默认完整消息 API 的单流在途工作集对应单个当前消息；需要完全流式处理大消息块时可直接使用 `BinaryGrpcWebFramer` 并在事件到达后立即消费/释放消息。

## 目录

- `grpc_web_framer/framer.py`：增量状态机、text/binary 门面和批量 API。
- `grpc_web_framer/text.py`：跨块 base64 解码。
- `grpc_web_framer/compression.py`：gzip/zlib/raw-deflate 流式解压。
- `grpc_web_framer/models.py`：`GrpcWebMessage`、`GrpcWebTrailer`、`ParseResult`。
- `grpc_web_framer/codec.py`：帧/trailer/响应编码辅助函数。
- `tests/test_grpc_web_framer.py`：21 个正确性、切块、错误、内存和协议边界测试。
- `benchmarks/bench_throughput.py`：吞吐与消息率基准。
- `examples/quickstart.py`：随机 7 字节切块示例。

## 协议参考

帧格式遵循 gRPC-Web 协议：首字节最高位区分 data（`0x00`/`0x01`）与 trailers（`0x80`/`0x81`），低 bit 表示压缩；其后为大端 4 字节长度和载荷。Trailer 载荷是 HTTP/1 风格 `name: value\r\n` 头块，必须位于响应末尾并包含 `grpc-status`。
