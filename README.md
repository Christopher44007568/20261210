# pdf_fragments

从网络传输的 PDF 片段中流式提取对象的解析器。输入里夹杂普通正文、二进制流对象和损坏的
xref 索引；解析器不依赖索引、不整文档载入、不猜测修补引用，只按字节流顺序发现并提交完整对象。

纯 Python 标准库实现（Python 3.9+），无第三方依赖。

## 题目要求与实现对应

| 要求 | 实现位置 | 证据 |
| --- | --- | --- |
| 每个对象给出稳定编号、起止位置、引用图 | `pdf_fragments/model.py`、`pdf_fragments/scanner.py`、`pdf_fragments/graph.py` | `tests/test_pdf_fragments.py::AdversarialFixtureTests` 逐偏移比对构造真值 |
| 流正文中像对象头的字节必须留在流内 | `/Length` 驱动的 `Window.skip_bytes`，扫描器只在流外查找头 | `test_fake_headers_remain_inside_streams`、`test_graph_invariant_under_chunking` |
| 声明流长度与实际字节不一致要明确报错 | `pdf_fragments/errors.py::StreamLengthMismatch`（code `STREAM_LENGTH_MISMATCH`） | `LengthMismatchTests` 覆盖值错误/截断/多字节三种腐败 + CLI 退出码 |
| 速度下限 80 MB/s | C 级正则定位头 + 1 MiB 分块 + 流负载按游标跳过 | `python3 -m pdf_fragments --benchmark`：256 MiB 夹具最佳约 1045 MiB/s（见下） |
| 最大单对象 1.2 倍资源预算 | 滚动窗口高水位断言 `max_window_bytes <= 1.2 * largest_object_extent`；流负载不落内存 | 基准 `resource_budget_passed`；CLI 256 MiB 峰值 RSS 74 MB（含 JSON 报告） |
| 完整对象才可提交 | 对象在 `endobj`/`endstream`+`endobj` 全部校验后才 yield；CLI 成功后原子替换输出 | `test_objects_commit_one_by_one_before_later_failure`、`test_cli_reports_error_and_writes_no_report` |
| 不整文档载入 | 固定块读 + 小滚动窗口；`parse_chunks` 接受网络分片；无 `read()` 全量调用 | `test_reads_are_bounded_and_window_stays_small` |
| 不猜测修补引用 | 只收集词法上真实的 `N G R`；缺失目标进 `graph.unresolved` | `test_reference_graph_matches_exactly`、`LexicalReferenceTests` |
| 对象数相同但引用图变化仍判失败 | 引用图按 PDF 词法扫描（字符串/注释/十六进制串/名字内的伪引用忽略），并按 `/Length` 隔离流 | `test_refs_inside_strings_comments_and_hex_are_ignored`、分片图一致性 |

## 目录

- `pdf_fragments/window.py` — 有界滚动窗口、分块读取、PDF 空白/词法原语、对象头正则。
- `pdf_fragments/scanner.py` — `BodyScan` PDF 词法扫描、`Parser` 状态机、流长度校验与提交规则、`parse_file/parse_stream/parse_chunks`。
- `pdf_fragments/model.py` — `ObjectRecord` / `Reference` / `StreamInfo` / `ParseReport` 与 JSON 序列化。
- `pdf_fragments/graph.py` — 引用图、邻接表、未解析引用、指纹。
- `pdf_fragments/errors.py` — 带稳定 `code` 的异常体系。
- `pdf_fragments/cli.py`、`pdf_fragments/__main__.py` — 命令行。
- `pdf_fragments/fixture.py` — 确定性对抗夹具生成器（测试与基准共用，也可供验收脚本构造样本）。
- `pdf_fragments/benchmark.py` — 吞吐/资源基准与硬阈值判定。
- `tests/test_pdf_fragments.py` — 25 个 unittest 用例。
- `run_all_tests.py` — 一键跑全部测试 + 基准。
- `bench/run_bench.py` — 基准包装脚本。

## 运行验证

```bash
# 全部单元/验收测试（stdlib unittest，无需 pytest）
python3 -m unittest discover -s tests -v

# 一键：测试 + 64 MiB 基准（任一硬指标失败则退出码非 0）
python3 run_all_tests.py

# 内置对抗样本自检（9 对象 / 9 边 / 1 未解析）
python3 -m pdf_fragments --selftest

# 解析文件，JSON 报告写到 stdout
python3 -m pdf_fragments path/to/fragment.bin

# 写报告文件（临时文件 + fsync + rename，失败不产生半截报告）
python3 -m pdf_fragments fragment.pdf -o report.json

# 每行一个对象记录；或从 stdin 读网络流
python3 -m pdf_fragments fragment.pdf --format ndjson
cat fragment.bin | python3 -m pdf_fragments -

# 基准：生成 128/256 MiB 对抗夹具并在独立子进程计时、测内存
python3 -m pdf_fragments --benchmark --size-mb 256 --object-count 8000 --big-stream-mb 32
python3 bench/run_bench.py --size-mb 128 --json
```

## 输出契约

`parse_file(...).to_dict()` 与 CLI JSON 的顶层结构：

```json
{
  "schema_version": 1,
  "tool": "pdf_fragments",
  "input": "fragment.bin",
  "object_count": 9,
  "stats": {
    "block_size": 1048576,
    "bytes_read": 134239484,
    "max_window_bytes": 2097152,
    "objects_committed": 3991
  },
  "objects": [
    {
      "seq": 1,
      "id": "obj-000001",
      "pdf_id": "1 0",
      "number": 1,
      "generation": 0,
      "kind": "dict",
      "start": 42,
      "end": 210,
      "range": [42, 210],
      "extent_bytes": 168,
      "header_start": 42,
      "header_end": 50,
      "endobj_start": 204,
      "endobj_end": 210,
      "int_value": null,
      "stream": null,
      "references": [
        {"number": 2, "generation": 0, "pdf_id": "2 0", "offset": 120, "target_seq": 2}
      ],
      "out_edges": ["2 0"]
    }
  ],
  "graph": {
    "nodes": ["1 0", "2 0"],
    "edge_count": 9,
    "unresolved_count": 1,
    "edges": [
      {"from": "1 0", "from_seq": 1, "to": "2 0", "offset": 120, "resolved": true}
    ],
    "adjacency": {"1 0": ["2 0"]},
    "unresolved": [
      {"from": "9 0", "from_seq": 9, "to": "99 0", "offset": 900, "resolved": false}
    ]
  }
}
```

编号口径：

- `seq` / `id`（`obj-000001`）：按扫描发现顺序的稳定编号，同一输入重复运行完全一致。
- `pdf_id`（`"N G"`）：PDF 自身的对象号与世代号，引用图的边一律使用该身份。
- 偏移均为从输入字节 0 开始的零基偏移，区间半开 `[start, end)`：
  `start` 是对象号首字节，`header_end` 紧跟 `obj`，`endobj_start/endobj_end` 是
  `endobj` 关键字跨度，`end` 是 `endobj` 之后第一个字节（对象完整范围）。
- 流对象额外给出 `stream.data_start/data_end`、`endstream_start/endstream_end`、
  `length_declared`、`length_source`（`literal`/`indirect`）与 `trailing_eol_bytes`。

## 解析语义

1. 分块窗口用编译正则 `N G obj`（PDF 空白含 NUL/TAB/LF/FF/CR/SP，关键字有边界）
   发现候选头；块间保留 64 字节重叠，头被切块也不会漏。
2. 候选头先过形态门控（头后首字节为 UTF-8 高位或非 `true/false/null` 的字母词时视为正文诱饵）。
3. 对象结构用 PDF 词法扫描：正确跳过 `%` 注释、`(...)` 嵌套字面串与转义、`<...>` 十六进制串、
   `/Name`；只在结构层把 `N G R` 记为引用。字符串/注释/名字里的同形字节不产生边。
4. 遇到流对象时，以字典中的 `/Length` 为唯一权威长度：消费 `stream` 后的一个 EOL，
   精确跳过 `Length` 个负载字节（负载内任何 `N G obj`、`endstream` 都只是数据），
   再允许一个 EOL 并要求 `endstream`，最后要求 `endobj`。
5. 长度不一致分两种情况都抛 `StreamLengthMismatch`（code `STREAM_LENGTH_MISMATCH`）：
   声明长度超过可用字节（截断，details 含 `declared/actual/reason=truncated`）；
   跳过声明长度后对不上 `endstream`（details 含 `declared/expected_endstream_offset/found_preview/reason=alignment`）。
   CLI 打印 `pdf-fragments: error[STREAM_LENGTH_MISMATCH] object N G at byte offset ...` 并以退出码 1 结束，
   且不会写出 `--output` 报告。
6. xref 表与 trailer 完全不参与定位（其中偏移故意损坏也无影响）；xref 流作为普通对象解析，
   其流数据同样按 `/Length` 隔离。
7. 引用目标不在本片段中时记入 `graph.unresolved`，不重新编号、不猜测目标。

库 API：

```python
from pdf_fragments import parse_file, parse_stream, parse_chunks, iter_objects

report = parse_file("capture.bin")          # 分块读，返回完整 ParseReport
report = parse_stream(pipe_fileobj)         # 任意二进制 file-like
report = parse_chunks(network_chunks)       # Iterable[bytes]，网络分片
for obj in iter_objects(open("capture.bin", "rb")):  # 逐个提交，内存更小
    print(obj.seq, obj.pdf_id, obj.start, obj.end, [r.pdf_id for r in obj.references])
```

异常均继承 `pdf_fragments.errors.PdfFragmentError`，带稳定 `code`、`offset`、`object_id`、`details`：
`STREAM_LENGTH_MISMATCH`、`OBJECT_HEADER_INVALID`、`FRAGMENT_TRUNCATED`、`UNSUPPORTED_LENGTH`。

## 实测性能与资源（本机，2026-12-10，16 核共享负载）

基准夹具由 `pdf_fragments.fixture.write_large_fragment` 确定性生成：含中文/英文正文噪声、
每个流内嵌多个假对象头与假 `endstream`、损坏 xref、未解析引用。

| 夹具 | 对象数 | 最大单对象 | 解析最佳吞吐 | 解析子进程 VmHWM | CLI 全链路 RSS |
| --- | --- | --- | --- | --- | --- |
| 128 MiB | 3991 | 16 MiB 流 | ~1820 MiB/s | ~20 MiB | — |
| 256 MiB | 7981 | 32 MiB 流 | ~1045 MiB/s | ~21 MiB | 74 MiB（含 6.8 MB JSON） |

基准在独立子进程中计时并读取 `/proc/self/status` 的 `VmHWM`（避免 `ru_maxrss` 跨 fork 继承父进程峰值）；
硬判定为最佳吞吐 `>= 80 MB/s` 且滚动窗口高水位 `<= 1.2 * 最大对象跨度`，任一不满足 `run_benchmark`
返回 `thresholds_passed=false`、CLI 基准退出码 1。4 KB 网络分片喂入 128 MiB 时实测约 1216 MiB/s，
偏移与引用图和文件路径完全一致。

## 验收脚本可复用的夹具

```python
from pdf_fragments.fixture import (
    build_adversarial_fragment,   # 9 对象对抗样本 + 精确偏移/期望边
    build_length_mismatch_fragment,  # ("value" | "truncate" | "extra")
    write_large_fragment,
)

built = build_adversarial_fragment()
# built.data: bytes；built.objects: 每个对象的 start/end/data_start/... 真值
# built.expected_edges / built.expected_unresolved: 引用图真值
```

## 范围说明

- 解析的是片段中显式出现的 `N G obj ... endobj` 对象；PDF 1.5+ 的对象流（ObjStm）内压缩对象、
  流解压（FlateDecode 等）不属于本任务的“片段对象发现”范围，流负载按字节边界隔离而非解码。
- `/Length` 为字面整数时完整支持；为 `N G R` 间接引用时，若目标整数对象已在扫描中提交则解析，
  否则抛出 `UNSUPPORTED_LENGTH` 明确报错——单遍流式解析不回头猜测前向引用。
