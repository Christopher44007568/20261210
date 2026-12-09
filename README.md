# LZ4 Frame Streaming Decoder

零第三方依赖的 C11 LZ4 Frame 解码库。实现重点是任意输入分块下的确定性、
独立/链接块、Skippable Frame、XXH32 帧头/块/内容校验、有界工作集和残缺流
明确失败。`python3 run_all_tests.py` 会自动构建并运行全部回归、CLI 分块矩阵
和性能/内存门，只依赖 Python 标准库与本机 C 编译器。

## 需求映射

| 要求 | 实现与验证 |
| --- | --- |
| 独立块 | `src/lz4frame.c` 的块解码器只允许引用当前块；`corpus` 中 B4–B7、`-BI` 官方帧逐字节通过 |
| 链接块 | 每个链接帧保留前一块末尾 64 KiB，并与当前输出区连续布局；手写跨块 offset/overlap 用例和官方 `-BD` 多块帧通过 |
| 可跳过帧 | 识别 `0x184D2A50..0x184D2A5F`，按长度丢弃载荷；支持其位于 LZ4 帧前、后或多个连续出现 |
| 内容校验 | 内置正确 XXH32；校验帧头 HC、可选 Block Checksum 和末尾 Content Checksum，校验失败绝不返回成功 |
| 分块稳定性 | 逻辑偏移只按已消费字节累计，与 `read` 返回粒度无关；C 测试比较 1/2/3/7/16/64/257/4096/65536 分块下的输出、块事件和错误偏移 |
| 块只发布一次 | 块完整解码且校验通过后才调用 block callback 和 sink；状态机随后推进，不会因后续分块重复发布已完成块 |
| 块末截断 | 缺少块头/End Marker/Block Checksum/Content Checksum 都返回具体 `LZ4F_ERR_TRUNCATED` 或校验错误，并记录稳定偏移 |
| 速度门槛 | 干净重建后的一键验收实测独立负载最佳 `1971.73 MB/s`、链接负载最佳 `2031.61 MB/s`，门限 `500 MB/s` |
| 工作集 | B7(4 MiB) 独立峰值比 `1.0156`，链接含 64 KiB 历史和 64 KiB 读取游标时比 `1.0313`，均 `<= 1.2` |
| 不整文件驻留 | 核心只保留 64 KiB 读取游标、一个最大块输出区和链接历史；不缓存完整压缩文件或完整解压结果 |

## 目录

- `include/lz4frame.h`：公共 C API、状态码和报告结构。
- `src/lz4frame.c`：帧扫描、状态机、XXH32 校验接入和增量 LZ4 块解码。
- `src/xxh32.h`：单头文件 XXH32 实现，已用官方 `xxh32sum` 和标准向量核对。
- `src/lz4frame_cli.c`：`decode`、`test`、`info`、`--read-chunk`、`--dictionary` 和 `--json`。
- `tests/test_lz4frame.c`：1185 项检查的回归/故障注入/内存测试。
- `tools/lz4_fixture.h`：测试与基准共用的帧构造器和简易 LZ4 块编码器。
- `bench/lz4frame_bench.c`：可重复的吞吐、延迟和缓冲区比例基准。
- `corpus/`：由官方 `lz4 1.9.4` 生成并固化的小型语料和原始期望文件。
- `scripts/generate_corpus.sh`：重新生成语料；可通过 `LZ4=/path/to/lz4` 指定参考工具。
- `run_all_tests.py`：一键构建、测试、CLI 矩阵、故障契约和基准验收。
- `artifacts/`：测试报告、基准 JSON 和运行摘要。

## 快速运行

```bash
python3 run_all_tests.py
```

也可以使用 Make：

```bash
make all
make test
make bench
```

无 `make` 时可直接编译：

```bash
cc -std=c11 -O3 -Wall -Wextra -Wpedantic -Iinclude \
  src/lz4frame.c src/lz4frame_cli.c -o build/lz4frame
cc -std=c11 -O3 -Wall -Wextra -Wpedantic -Iinclude \
  tests/test_lz4frame.c src/lz4frame.c -o build/test_lz4frame
cc -std=c11 -O3 -Wall -Wextra -Wpedantic -Iinclude \
  bench/lz4frame_bench.c src/lz4frame.c -o build/lz4frame_bench
```

## CLI

```bash
# 解码到文件
./build/lz4frame decode corpus/frames/det-link-b4-bx.lz4 output.bin

# 只做完整性校验，不写输出
./build/lz4frame test --json corpus/frames/det-link-b4-bx.lz4

# 查看每个块的稳定边界
./build/lz4frame info corpus/frames/det-link-b4-bx.lz4

# 强制源读取粒度，验证分块不变性
./build/lz4frame decode --read-chunk 1 corpus/frames/det-link-b4-bx.lz4 output.bin

# 使用外部字典（可选）
./build/lz4frame decode --dictionary dict.bin frame.lz4 output.bin
```

成功时 CLI 退出码为 0；截断、magic/头/校验和/LZ4 数据错误均返回非零，并在
stderr 和 `--json` 报告中给出 `error_offset`、frame/block 编号和原因。

## 库 API 形态

解码器采用小型 pull source / sink 接口，避免把整个输入或输出放入内存：

```c
static lz4f_status read_source(void *ctx, uint8_t *dst, size_t cap,
                               size_t *read_count);
static lz4f_status write_sink(void *ctx, const uint8_t *data, size_t size);

lz4f_source source = { &my_reader, read_source };
lz4f_sink sink = { &my_writer, write_sink };
lz4f_options options = {0};
options.on_block = my_block_boundary_callback; /* 可选 */

lz4f_report report;
lz4f_status status = lz4f_decode(&source, &sink, &options, &report);
```

`read` 回调可以每次返回任意字节数；`ChunkSource` 示例见
`tests/test_lz4frame.c`。块回调在块校验通过后、sink 发布前后的单次提交点
触发；`lz4f_report` 暴露消费偏移、输出字节、frame/block 数、峰值缓冲区和
校验和期望值/实际值。

## 验证结果

最近一次 `python3 run_all_tests.py` 生成的
`artifacts/run-summary.json`：

- C 回归：`1185 checks, 0 failures`，报告见
  `artifacts/acceptance-report.json`。
- CLI 分块矩阵：13 个语料帧 × 4 种读取粒度，共 52 组全部逐字节匹配。
- 故障契约：删除 Content Checksum 前缀、翻转校验和字节均返回非零。
- 独立 B7 64 MiB 混合负载：最佳 `1971.73 MB/s`，缓冲区比 `1.0156`，见
  `artifacts/benchmark-report.json`。
- 链接 B7 32 MiB 混合负载：最佳 `2031.61 MB/s`，缓冲区比 `1.0313`，见
  `artifacts/benchmark-linked-report.json`。
- AddressSanitizer + UndefinedBehaviorSanitizer 下完整回归通过，无泄漏、
  越界或未定义行为报告。

开发阶段还使用官方 `lz4 1.9.4` 生成 96 个组合（B4/B5/B6/B7 ×
独立/链接 × Block Checksum 开关 × Content Checksum 开关），并对每个文件用
5 种分块解码，结果全部与原始数据一致；`corpus/` 中保留了其中代表性样本。

性能数值来自当前容器（AMD Ryzen 7 9700X、Ubuntu 24.04、GCC 13.3 `-O3`）。
上面的报告值是在多个并行任务运行时的干净验收结果；空闲时同一基准曾达到约
`2.7 GB/s`。容器并发负载会影响绝对值，但即使取干净验收中的较低值，相对
`500 MB/s` 门限仍有约 4 倍余量；测试使用
包含 XXH32 内容校验和块校验的帧，没有关闭核验来换取速度。

## 范围说明

- 支持 LZ4 Frame 规范的 version 1、BD 块上限 64 KiB/256 KiB/1 MiB/4 MiB、
  独立与链接块、Block/Content XXH32、Content Size、Dictionary ID 字段解析、
  Skippable Frame 和多帧拼接。
- 可选 `options.dictionary` 可注入外部字典尾 64 KiB；CLI 对应
  `--dictionary`。
- 不支持旧版 Legacy LZ4 格式（magic `0x184C2102`）；遇到未知 magic 会明确
  返回 `LZ4F_ERR_MAGIC`，不会把残缺或非 LZ4 数据误判为成功。
