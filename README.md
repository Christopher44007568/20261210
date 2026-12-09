# MQTT 5 Fragmented PUBLISH Parser

面向物联网 MQTT 5 连接的分片 PUBLISH 解析器，包含两层实现：

- `src/mqtt5_publish/parser.py`：纯 Python 状态机与完整对象模型，是可读、可移植的参考实现和测试预言。
- `native/mqtt5_publish.c`：C11 高性能流式核心，通过 `src/mqtt5_publish/native_binding.py` 的 `ctypes` 绑定使用；仓库已包含为本机编译的 `src/mqtt5_publish/native/libmqtt5_fast.so`。

两种实现都只在一个 PUBLISH 的声明长度和实际字节完整后输出报文。任意 `feed()` 分片边界、一字节分片和跨 chunk 的剩余长度、属性、主题别名、载荷都使用同一连接状态与绝对流偏移。

## 需求对应

- **剩余长度**：实现 MQTT 5 Variable Byte Integer 的 1–4 字节解码、续位和最小编码检查；剩余长度只用于边界比较，绝不用声明值直接分配缓冲区。
- **分片语义**：`feed(chunk)` 可接收任意大小字节；未完整包保留在解析器中，不会提前交付订阅端。
- **属性表**：按线上顺序保留属性；解码 PUBLISH 允许的 Payload Format、Message Expiry、Content Type、Response Topic、Correlation Data、Subscription Identifier、User Property、Topic Alias 等。多个 User Property/Subscription Identifier 按出现顺序保留；非多值属性重复时报错；未知属性保留原始 TLV，不删除。
- **主题别名**：维护连接级别名绑定；非空 Topic Name 加别名会建立或更新绑定，空 Topic Name 使用当前绑定。别名 `0`、超过协商最大值、未绑定空主题均产生带绝对偏移的错误；重置连接会清空绑定，不跨连接携带。
- **载荷与字段**：`payload` 是精确字节副本；主题、QoS、DUP、RETAIN、Packet Identifier、属性和 `packet_end` 与完整输入一致。
- **错误偏移**：错误携带拼接流中的绝对 `offset`、字段名和 MQTT reason code；同一输入一次性解析与逐字节分片的错误偏移一致。
- **每条一次**：完整 PUBLISH 在状态机中只消费一次；`PublishSubscriber` 的 handler 每个报文只调用一次，半包不会进入 handler。
- **内存**：不为声明的最大剩余长度 `268,435,455` 预分配；C 核心只缓冲实际收到的未消费字节和有界元数据。
- **性能与资源**：当前容器使用 GCC 13 `-O3 -march=native` 构建；`artifacts/benchmark-report.json` 中 C 核心门限工作负载最低吞吐为 `3532.7 MB/s`，最大解析器记账内存为 `91107 bytes`，满足 `350 MB/s` 和 `96 KiB` 要求。数字是本机复现结果，可用下面命令重测。

## 快速验证

```bash
python3 run_all_tests.py

# 原生库缺失且存在 cc 时，会先构建 C 核心再运行测试
bash run_tests.sh

python3 benchmarks/bench_throughput.py \
  --include-python-reference \
  --write artifacts/benchmark-report.json

bash native/build_native.sh
```

24 个 unittest 覆盖 VBI 边界、五种以上分片模式、40 组随机分片、一字节分片、半包不交付、别名绑定/重绑/隔离/错误偏移、全部 PUBLISH 属性顺序、未知属性保留、UTF-8/NUL 错误、超大声明长度不分配，以及 C 绑定与纯 Python 实现的随机流等价。

## Python API

```python
from mqtt5_publish import PublishStreamParser

parser = PublishStreamParser(topic_alias_maximum=65535)
messages = []
for chunk in network_chunks:  # bytes / bytearray / memoryview
    messages.extend(parser.feed(chunk))
parser.eof()  # 流结束仍有半包时抛出 MqttParseError

for message in messages:
    print(message.sequence, message.topic, message.qos, message.payload)
    print(message.properties.as_list())
    print(message.offset, message.packet_end)
```

订阅回调只接收完整报文：

```python
from mqtt5_publish import PublishSubscriber

def on_publish(message):
    deliver_to_subscribers(message.topic, message.payload, message.properties)

subscriber = PublishSubscriber(handler=on_publish)
subscriber.feed(chunk)
```

C 高性能核心的 ctypes 模型：

```python
from mqtt5_publish.native_binding import NativePublishParser

parser = NativePublishParser(topic_alias_maximum=16)
messages = parser.feed(stream_or_chunks)
parser.eof()
print(parser.memory_used(), parser.alias_bindings)
```

命令行：

```bash
PYTHONPATH=src python3 -m mqtt5_publish.cli sample.mqtt --chunk-size 4096
PYTHONPATH=src python3 -m mqtt5_publish.cli sample.mqtt --summary
PYTHONPATH=src python3 -m mqtt5_publish.cli sample.mqtt --native --summary
```

## 结构与范围

```text
src/mqtt5_publish/errors.py          # 绝对偏移与 MQTT reason code
src/mqtt5_publish/vbi.py             # Variable Byte Integer
src/mqtt5_publish/properties.py      # 属性注册表与有序 PropertyTable
src/mqtt5_publish/model.py           # PublishMessage
src/mqtt5_publish/parser.py          # 纯 Python 分片状态机
src/mqtt5_publish/native_binding.py  # C 核心 ctypes 绑定
src/mqtt5_publish/cli.py             # JSONL / summary CLI
native/mqtt5_publish.c/.h           # C11 高性能流式核心
native/bench_mqtt5_native.c          # C 吞吐/内存基准
tests/                               # unittest 回归
benchmarks/bench_throughput.py       # 350 MB/s、96 KiB 门限报告
artifacts/benchmark-report.json      # 本机测量结果
```

本项目聚焦 MQTT 5 `PUBLISH` 与连接级 Topic Alias 状态，不包含 socket、TLS、QoS ACK 状态机或 broker 订阅匹配。QoS 1/2 的 Packet Identifier 会精确保留，供上层发送 PUBACK/PUBREC；解析器本身不产生确认报文。

没有 C 编译器且未携带 `.so` 时，`PublishStreamParser` 仍可运行全部正确性逻辑；`NativePublishParser` 会抛出 `NativeLibraryUnavailable`，相关测试自动跳过。
