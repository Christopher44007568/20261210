# 20261210

Repository initialized for 20261210.

## 流式 Avro 容器分片读取器

纯标准库 Python 实现的 Avro Object Container File 增量读取器，支持把容器以
任意大小的字节分片喂入，并保证与一次性读取完全一致的结果。

### 能力与保证

- **分片读取**：`feed(chunk)` 接受任意大小（含逐字节）的分片，`finish()`
  声明流结束；状态机在分片边界自动续读，不重放已消费字节。
- **schema 可变化**：支持拼接（concat）容器，每个 header 可携带不同 schema；
  字段身份由 `FieldBinder` 按 `(记录全名, 字段名)` 稳定分配，id 一经分配
  永不复用或改绑，删除字段后新增的同名字段不会窃取旧身份。
- **空压缩块**：零记录块（含压缩后体为空）正常处理并产出 `SyncEvent`。
- **半截输入**：流在任意字节处截断都会抛出 `AvroTruncation`，其 `offset`
  是首个缺失字节的绝对位置；逐分片与一次性读取的异常类型和位置逐字节一致。
- **同步标记**：每个块的 16 字节 sync 在块被解码前校验，错配抛出
  `AvroFormatError` 并给出标记起始偏移。
- **跨块身份不重复**：记录通过全局递增序号与稳定字段绑定区分，块内、块间
  均不重复；仅条数相同但顺序或字段身份变化仍判失败。
- **有界内存**：只保留当前在途块（加上有界的解压/列式工作窗口），不缓存
  历史；块在 sync 校验通过后才解码。
- **编解码器**：`null`、`deflate`、`bzip2`、`xz/lzma`；`snappy`、
  `zstandard` 在当前构建不可用时给出明确的 `AvroCodecError`。

### 两种消费方式

逐记录事件 API（通用，支持全部 Avro 类型，纯 Python）：

```python
from avro_stream import ContainerReader

reader = ContainerReader()
events = []
for chunk in chunks:
    events.extend(reader.feed(chunk))
events.extend(reader.finish())
for event in events:
    if hasattr(event, "record"):
        record = event.record
        record.values      # 按 writer schema 字段顺序
        record.bindings    # 稳定字段身份 id
```

列式批量 API（扁平 schema 的原生快速路径，避免逐记录对象分配）：

```python
from avro_stream import read_batches

for batch in read_batches(data):
    batch.column("id")     # 整列，按行序
    batch.to_records()     # 或物化为 dict
```

### 性能

扁平 record 块通过 `src/avro_stream/native` 下的 C 共享库（经 ctypes 加载，
无需 CPython 开发头）一次性解码为列式存储，吞吐远超 200 MB/s；无共享库时
自动回退到等价的纯 Python 引擎，正确性不变。

构建原生库（需要 `cc`/`gcc`，可选）：

```bash
bash src/avro_stream/native/build.sh
```

### 测试

```bash
python3 tests/test_stream.py        # 功能与分片一致性
python3 tests/test_error_parity.py   # 出错位置/类型一致性
python3 tests/test_resources.py      # 内存边界与吞吐
```
