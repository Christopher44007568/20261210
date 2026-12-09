# jpegscan：分片 JPEG 结构扫描器

`jpegscan` 是零第三方依赖的 C11 组件，用同一个增量状态机处理整块输入、任意网络分块和逐字节输入。它只做 JPEG 语法导航与结构校验，不解码 Huffman、不生成像素；目标是在分块方式变化时保持尺寸、段长度、数据区间和拒绝原因完全一致。

## 需求对应

| 要求 | 实现 |
| --- | --- |
| 找到量化表 | 解析所有 `DQT (FFDB)` 段；支持一段多表、8/16 位表项、表 ID、精度和 64 个量化值；重复表 ID 明确拒绝 |
| 找到帧头 | 支持 `SOF0/1/2/3/5/6/7/9/A/B/D/E/F`；解析精度、宽高、组件数、采样因子和量化表引用；完整校验前不提交帧结果 |
| 找到压缩区 | 严格按 SOS 头长度计算 `data_offset = sos_offset + 2 + declared_length`，记录压缩区结束标记、原始长度和终止码 |
| 找到重启点 | 压缩区内识别 `FFD0..FFD7`，记录序号、码值和绝对偏移；支持多个 SOS 扫描 |
| 填充转义 | 识别 `FF00` 字节填充转义并记录每个 `FF` 前缀；兼容标记前连续 `FF` 填充 |
| 伪标记隔离 | 熵数据中只有 `FF00` 是转义、`FFD0..FFD7` 是重启；其他 `FFxx` 才是压缩区后的控制标记，不会把转义后的形似字节误判为段 |
| 分块一致性 | `feed()` 不依赖读取粒度；C 测试比较 1/2/3/5/7/13/16/31/64/127/257/4096 字节与整块的完整报告 |
| 重复/截断 | 检查 SOI/SOF/量化表重复、长度小于 2、声明长度越界、DQT/SOF/SOS 头不完整、EOF 缺 EOI/扫描未终止等 |
| 损坏头部 | SOF 字段或长度无效时返回错误，报告中不会出现成功的像素尺寸；高度为 0 的合法 DNL 场景可延后到 `FFDC` 更新 |
| 性能/资源 | 热路径为顺序状态机；64 KiB 分块基准约 `603 MB/s`，256 MiB 基准最佳约 `596 MB/s`；基准扫描器堆占用约 `41 KB`（256 MiB、稀疏事件） |

## 构建与验收

```bash
./scripts/check.sh
```

该脚本会：

- 用 `cc -std=c11 -Wall -Wextra -Wpedantic -Wshadow` 构建库、CLI、C 测试和基准；
- 运行 987 行 C 差分/损坏测试，包括已知偏移、13 种分块、已知夹具的全部 155 个截断前缀；
- 运行 `tests/test_cli.py` 的 5 个 CLI 黑盒测试；
- 构建并运行 AddressSanitizer + UndefinedBehaviorSanitizer 测试；
- 运行 64 MiB 吞吐/内存门禁，要求不低于 `300 MB/s` 且扫描器堆工作集小于 `1 MiB`。

也可以单独使用：

```bash
make test
make sanitize
make bench BENCH_BYTES=268435456 BENCH_REPEATS=3
```

`tests/fixtures/*.jpg` 是由 `tools/gen_real_fixtures.go` 用 Go 标准库生成的真实基线 JPEG。夹具已随仓库保留；`make test` 会在找到 Go 时重新生成，找不到时直接使用已有文件。

## CLI

```bash
./build/jpegscan scan --json photo.jpg
./build/jpegscan scan --chunk-size 1 --json photo.jpg
./build/jpegscan scan --chunk-size 65536 photo.jpg
./build/jpegscan scan --counts-only huge.jpg
./build/jpegscan scan --json - < photo.jpg
```

常用选项：

- `--json`：输出完整结构化报告。
- `--chunk-size BYTES`：模拟网络分片，默认 `65536`，范围 1..64 MiB。
- `--lenient`：关闭严格语义检查（如缺失 DQT 引用、DNL 未解析），但语法截断和结构边界仍检查。
- `--counts-only`：不保存每个 RST/`FF00` 偏移数组，只保留总数；适合事件极多的超大流。

退出码：`0` 成功；`2` 参数错误；`3` JPEG 结构拒绝；`4` 文件读取失败。

## C API

```c
#include "jpegscan/jpeg_scan.h"

jpegscan_scanner *scanner = jpegscan_scanner_create(NULL);
jpegscan_status status = JPEGSCAN_OK;

for (;;) {
    uint8_t chunk[65536];
    size_t n = read_some_network_chunk(chunk, sizeof(chunk));
    if (n == 0) break;
    status = jpegscan_scanner_feed(scanner, chunk, n);
    if (status != JPEGSCAN_OK) break;
}
if (status == JPEGSCAN_OK) {
    status = jpegscan_scanner_finish(scanner);
}

const jpegscan_report *report = jpegscan_scanner_report(scanner);
if (status == JPEGSCAN_OK) {
    const jpegscan_frame *frame = &report->frames[0];
    const jpegscan_scan *scan = &report->scans[0];
    printf("%ux%u data=[%" PRIu64 ",%" PRIu64 ")\n",
           frame->width, frame->height, scan->data_offset, scan->data_end);
} else {
    fprintf(stderr, "%s at %" PRIu64 "\n", report->reason,
            report->error_offset);
}

jpegscan_scanner_destroy(scanner);
```

整块输入也可以使用所有权清晰的便捷接口：

```c
jpegscan_report report;
jpegscan_status status = jpegscan_scan_buffer(data, length, &report);
/* 使用 report ... */
jpegscan_report_free(&report);
```

## 偏移契约

所有偏移都是相对于 JPEG 首字节的零基绝对偏移，且与分块无关。

- 长度段 `marker`：`offset` 是有效 `FF` 前缀；`length_offset = offset + 2`；长度字段为大端 `L`；`payload_offset = offset + 4`；`end_offset = offset + 2 + L`。
- SOS 压缩区起点：`scan.data_offset = scan.header_end = sos_offset + 2 + SOS_declared_length`。
- 压缩区终点：`scan.data_end = scan.terminator_offset`，即结束标记的有效 `FF`；`raw_data_length = data_end - data_offset`。
- `FF00` 转义记录的是转义对中 `FF` 的位置；`FFD0..FFD7` 记录的是重启标记 `FF` 的位置。
- 若标记前出现连续 `FF` 填充，`offset` 取最后一个 `FF`，`run_start_offset` 记录首个 `FF`；普通 JPEG 中二者相同。

## 稳定拒绝原因

报告中的 `reason` 是稳定的机器可读字符串，常见值包括：

- `invalid_soi`、`truncated_soi`、`missing_soi`
- `expected_marker_prefix`、`invalid_marker_code`、`unexpected_stuffing_outside_scan`
- `segment_length_below_two`、`truncated_segment_length`、`truncated_segment_payload`
- `invalid_dqt`、`duplicate_quantization_table`
- `invalid_frame_header`、`invalid_frame_width`、`invalid_frame_component`、`duplicate_frame_header`
- `invalid_scan_header`、`invalid_scan_header_length`、`scan_component_not_in_frame`
- `invalid_dri`、`invalid_dnl_length`
- `truncated_entropy_data`、`truncated_marker_prefix_in_scan`、`trailing_data_after_eoi`
- `missing_frame_header`、`missing_scan`、`missing_quantization_table`、`dimensions_not_resolved`

`error_offset` 固定指向错误结构起点或首个缺失边界；同一输入无论怎样分块，状态、原因和偏移都相同。

## 内存与性能

扫描器不缓存整个 JPEG，也不缓存压缩区；跨块只保留少量标记/头解析状态。段、表、帧、扫描和事件数组属于结果集合：

- 默认模式保存 RST/转义偏移，适合测试和常规文件。
- `jpegscan_options.collect_restart_offsets=0` 或 CLI `--counts-only` 下只维护 `restart_total` 与 `stuffing_count`，事件再多也不会让偏移数组增长。
- `jpegscan_scanner_heap_bytes()` 报告扫描器及结果向量当前持有的堆字节数。

当前容器（Ubuntu 24.04、GCC 13.3、AMD Ryzen 7 9700X、16 核）中的实测记录：

- `artifacts/benchmark.txt`：64 MiB、64 KiB 分块、3 次最佳 `602.74 MB/s`，扫描器堆 `11,944` 字节。
- `artifacts/benchmark-256m.txt`：256 MiB、64 KiB 分块、3 次最佳 `596.36 MB/s`，扫描器堆 `41,128` 字节。
- 4 MiB 密集事件测试包含 `65,536` 个 `FF00` 和 4 个 RST；关闭偏移收集后断言扫描器堆低于 `1 MiB`。

共享机器负载会影响绝对吞吐；性能门使用最佳重复值并保留 JSON 行。

## 目录

- `include/jpegscan/jpeg_scan.h`：公共 C ABI、报告结构和选项。
- `src/jpeg_scan.c`：增量状态机、向量报告、严格校验和一次性缓冲区接口。
- `src/cli.c`：`scan` 命令、JSON/文本输出和分块参数。
- `tests/test_jpeg_scan.c`：构造夹具、精确偏移、分块差分、截断矩阵、损坏/重复、DNL、多扫描、真实 JPEG、Sanitizer 和内存预算。
- `tests/test_cli.py`：CLI JSON 分块一致性和截断退出码测试。
- `benchmarks/bench_jpeg_scan.c`：流式合成大样本、吞吐、事件计数和工作集门禁。
- `tools/gen_real_fixtures.go`：生成真实基线 JPEG 夹具。
- `scripts/check.sh`：一键构建、测试、Sanitizer 和性能验收。
