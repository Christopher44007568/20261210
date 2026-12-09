# gzflow：流式 gzip / zlib 拼接成员解压组件

`gzflow` 是一个 C11 流式解压组件，用同一套增量状态机处理整块、随机小块和逐字节输入。它支持拼接的 gzip/zlib 成员、zlib preset dictionary（`FDICT`）与 DEFLATE 32 KiB 滑动窗口依赖、gzip CRC32/ISIZE 和 zlib Adler-32 尾校验、任意截断、校验和错误、坏成员隔离、稳定错误偏移和有界工作集。

DEFLATE 解码内核复用系统 zlib 运行时（`libz.so.1`，实测 zlib 1.3）；gzip/zlib 分帧、成员划分、字典契约、校验、严格事务发布、分块等价性和资源记账均由本项目实现。源码自带稳定的 zlib ABI 声明，因此最小容器中即使没有 `zlib.h` 和 `libz.so` 开发符号链接，也可直接链接运行时 `libz.so.1`。

## 需求映射

| 要求 | 实现与验证 |
| --- | --- |
| 拼接成员 | `src/gzflow.c` 的顶层循环在一个成员尾校验完成后继续读取下一成员头；支持 gzip+gzip、zlib+zlib、gzip+zlib 混合拼接。C 测试覆盖 3 个混合成员和 64 个空 gzip 成员；CLI 对 9 个语料、72 组固定切块和 18 组随机切块逐字节比对。 |
| 字典依赖 | 支持 zlib `FDICT`：解析 4 字节 `DICTID`，用字典 Adler-32 核对后调用 `inflateSetDictionary`；也提供 dictionary provider 回调。正确字典可逐字节还原，缺字典或错字典返回 `GZFLOW_ERR_DICTIONARY` 且不发布输出。DEFLATE 自身的 LZ77 回溯使用最大 32 KiB 窗口。 |
| 尾部校验 | gzip 校验 CRC32 与 ISIZE；zlib 校验大端 Adler-32。报告包含 `trailer_offset`、期望值、实际值和成员边界；校验失败返回 `GZFLOW_ERR_CHECKSUM` 或 `GZFLOW_ERR_LENGTH`。 |
| 截断与校验错误 | 测试枚举小 gzip 的全部前缀和多个 zlib 前缀，覆盖 magic、头部、DEFLATE、尾长度和尾字节缺失；翻转 CRC/Adler/ISIZE/压缩载荷/头部 CRC 均有断言。错误偏移按逻辑已消费字节累计，不随 `read` 粒度变化。 |
| 分块一致性 | 所有状态只依赖输入字节流和逻辑偏移；C 差分测试比较 1、2、3、5、7、13、64、257、4096 字节切块及 5 个确定性随机切分种子下的输出、成员边界、偏移和校验值。CLI `info --chunk 1/4096/--random-seed` 的 JSON 成员报告完全相同。 |
| 坏成员隔离 | 默认严格模式先完整验证当前成员，任何头部、DEFLATE、字典、截断或尾校验错误都立即终止；不会跳过坏成员去扫描后续 magic。测试构造“坏 CRC 成员 + 合法成员”和“坏 magic + 合法成员”，确认输出为空、成员数为 0、无成员回调，错误停在第一个坏成员尾部。 |
| 不提前交付校验失败数据 | 严格模式第一遍解码时丢弃输出并计算校验，尾校验通过后才回绕到成员起点，第二遍把已验证字节直接写入调用方 sink；失败路径上 sink 写入次数为 0。CLI 解码先写临时文件，成功后原子 `rename`，失败会删除临时文件。 |
| 不是完整输出缓存 | 核心只保留 4 KiB 游标块、4 KiB 解码输出块、zlib 的 32 KiB 窗口和少量 Huffman/状态表；第二遍回放直接写 sink，不累计完整解压结果。每个成员结束后 codec 销毁，工作集不随历史输出增长。 |
| 吞吐门槛 | 当前容器（AMD Ryzen 7 9700X、Ubuntu 24.04、GCC 13、64 MiB 负载）实测单遍流式内核 best-of-5 `315.95 MB/s`；包含“验证遍 + 回放发布遍 + 一次校验”的默认严格事务路径 best-of-9 `204.60 MB/s`，均高于 `160 MB/s`。 |
| 内存预算 | 基准报告 `peak_decoder_bytes=15464`，相对 `GZFLOW_WINDOW_BYTES=32768` 的比例为 `0.4719`，低于 `1.2`。该值统计 zlib 窗口之外的峰值解码状态、4 KiB 输入/输出块和 zlib stream 结构；`peak_window_bytes` 单独记录 32 KiB 窗口。 |
| 内存安全 | `make sanitize` 使用 ASan+UBSan 运行全部 982 项 C 检查，结果 0 失败、无泄漏/未定义行为报告。 |

## 快速运行

```bash
python3 run_all_tests.py
```

该脚本只依赖 Python 标准库和本机 C 编译器/`libz.so.1`，会自动：

1. 用 `make all` 构建静态库、CLI、C 测试和基准；
2. 编译字典夹具生成器；
3. 运行 982 项 C 回归检查并写 `artifacts/unit-report.json`；
4. 生成 gzip/zlib/拼接/字典语料；
5. 运行 72 组固定切块、18 组随机切块和成员报告一致性检查；
6. 验证截断、CRC/Adler 损坏、坏成员后接合法成员、字典缺失/错误；
7. 运行 64 MiB stream/strict 基准并执行 `160 MB/s` 与 `1.2x` 内存门禁；
8. 写 `artifacts/run-summary.json`、`artifacts/benchmark-stream.json` 和 `artifacts/benchmark-strict.json`。

也可以分步使用 Make：

```bash
make all
make test
make bench
make sanitize
```

在本仓库使用的隔离 GCC wrapper 中运行 sanitizer 时，如动态库路径未自动包含 ASan runtime，可使用：

```bash
LD_LIBRARY_PATH=/home/hj/.local/lz4-gcc-root/usr/lib/x86_64-linux-gnu make sanitize
```

## CLI

```bash
# 逐字节读取并解码到文件；默认 strict，校验通过后原子发布
./build/gzflow decode --chunk 1 input.gz output.bin

# 随机 1..64 字节切块（确定性种子）
./build/gzflow decode --random-seed 20261210 input.gz output.bin

# 只校验，不写输出；输出结构化成员报告
./build/gzflow test --chunk 7 --report report.json input.z

# 查看稳定成员边界和校验值，JSON 输出到 stdout
./build/gzflow info --chunk 4096 concat.gz

# 使用 zlib FDICT 预设字典
./build/gzflow decode --chunk 1 --dictionary dict.bin dict-member.zdd output.bin

# 非回绕管道可使用单遍流式模式；校验错误仍会返回非零
cat input.gz | ./build/gzflow decode --mode stream - output.bin
```

CLI 退出码：`0` 成功；`2` 参数错误；`3` 截断；`9` 校验和错误；其他非零表示格式、字典、I/O 或 sink 错误。`--report` JSON 包含每个成员的偏移、压缩/解压长度、期望与实际校验值以及资源计数。

## C API 示例

```c
#include "gzflow.h"

static gzflow_status write_output(void *ctx, const uint8_t *data, size_t size) {
    FILE *out = ctx;
    return fwrite(data, 1, size, out) == size ? GZFLOW_OK : GZFLOW_ERR_SINK;
}

gzflow_memory_source source_storage;
gzflow_memory_source_init(&source_storage, compressed, compressed_len,
                          4096, 0, 0);
gzflow_source source = gzflow_memory_source_as_source(&source_storage);

FILE *out = fopen("output.bin", "wb");
gzflow_sink sink = { out, write_output };

gzflow_options options;
memset(&options, 0, sizeof(options));
options.strict_verified_publish = 1;  /* 先验证成员，再发布 */

gzflow_report report;
gzflow_report_init(&report);
gzflow_status status = gzflow_decode(&source, &sink, &options, &report);
fclose(out);

if (status != GZFLOW_OK)
    fprintf(stderr, "%s at %llu: %s\n", gzflow_status_name(status),
            (unsigned long long)report.error_offset, report.message);

gzflow_report_free(&report);
```

对于自定义流式源，只需实现 `read`；严格事务模式还需实现可选的 `rewind`。内存源和普通文件 CLI 都提供回绕能力。若源是不可回绕管道，可设置 `strict_verified_publish=0` 使用低延迟单遍模式；需要“坏成员零输出”的事务语义时，应使用可回绕源、文件或由调用方提供可重放缓冲。

## 目录

- `include/gzflow.h`：公共 C API、状态码、成员报告、选项和内存源。
- `src/gzflow.c`：游标、CRC32/Adler32、gzip/zlib 头解析、zlib 接入、拼接循环、严格两遍事务和资源记账。
- `src/gzflow_zlib.h`：稳定的 zlib ABI 声明与常量。
- `src/gzflow_cli.c`：`decode` / `test` / `info`、切块模拟、字典、JSON 报告和原子输出。
- `tests/test_gzflow.c`：982 项差分、故障注入、字典、可选头、资源和 sink 检查。
- `tools/gzflow_fixture.h`：测试/基准共用的 gzip、zlib、FDICT 和拼接夹具构造器。
- `tools/make_dict_fixture.c`：CLI 字典黑盒测试夹具生成器。
- `bench/gzflow_bench.c`：64 MiB 可重复吞吐、最佳/中位时间和内存比例 JSON 基准。
- `run_all_tests.py`：一键构建、测试、CLI 矩阵、故障契约和性能门禁。
- `artifacts/`：测试报告、基准 JSON 和运行摘要；大型生成语料/输出由 `.gitignore` 排除。

## 实测结果

`artifacts/run-summary.json` 是最近一次干净一键验收的摘要：

- C 检查：`982` 项，`0` 失败；ASan+UBSan：`982` 项，`0` 失败。
- CLI：`72` 组固定切块解码、`18` 组随机切块解码、9 个语料用例全部匹配。
- Stream 最佳吞吐：`315.95 MB/s`（best-of-5），辅助状态/窗口：`0.4719`。
- Strict 最佳吞吐：`204.60 MB/s`（best-of-9），辅助状态/窗口：`0.4719`。
- 性能门槛：`>= 160 MB/s`；内存比例门槛：`<= 1.2`，两项均通过。
