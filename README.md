# iutf8：增量 UTF-8 解码器与 NFC 流规范化

`iutf8` 是一个无 C++ 依赖的 C11 组件，用同一套增量状态机处理整块输入、
任意固定切块、确定性随机切块和逐字节输入。所有全局偏移只按原始字节累计，
因此分块边界不会改变码点边界、错误偏移、恢复位置或 NFC 结果。

## 需求映射

| 要求 | 实现与验证 |
| --- | --- |
| 任意字节切分、半码点 | `iutf8_decoder` 只保存当前最多 4 字节序列和少量状态；跨块半码点在下一次 `feed` 或 `finish` 时完成/报告。C 测试枚举 1/2/3/5/7/13/64/257/4096 字节切块和 12 组随机切块，事件结构体逐字节比较。 |
| 非法代理、超长、超范围 | 严格拒绝 `C0/C1` 超长、`E0 80..9F`、`ED A0..BF` 代理、`F0 80..8F`、`F4 90..BF`、孤立续字节和 `F5..FF`。错误事件包含起点、收费终点、首个判定字节和原始字节快照。 |
| 坏序列恢复 | 错误后按确定性最大前缀规则恢复；意外字节会在同一全局偏移重新进入空闲状态，随后继续输出下一合法字符。错误路径不生成 U+FFFD，也不修改原始偏移。 |
| BOM 切换 | 支持 `strip-first`（默认，识别跨块 `EF BB BF`，输出 BOM 事件但不进入文本/NFC）和 `pass-first`（作为 `U+FEFF` 码点）。BOM 可被任意切块拆开。 |
| 长文本 NFC | `src/iutf8_nfc_icu.c` 使用系统 ICU 74 NFC，并以 ICU 规范化边界谓词切出可安全提交的簇；块内批量规范化、有界 `uint32_t[4096]` 待提交数组。错误事件会强制冲刷当前规范化簇，避免跨坏序列组合。 |
| 分块等价 | `run_all_tests.py` 对约 212 KB 随机字节和 25 KB 边界语料运行 12 种切块，比较 JSON 事件流；对约 2 MB Unicode 语料比较 12 种切块的 NFC 字节，并与 Python `unicodedata.normalize("NFC")`（Unicode 15.0）逐字节对照。 |
| 吞吐 | 当前 Ryzen 7 9700X、GCC 13、`-O3 -march=native`、64 MiB 混合语料 best-of-7：解码约 `417 MiB/s`（`437.7 MB/s` 十进制），超过 `400 MB/s` 门槛；纯 ASCII 事件路径核心微基准约 `850–920 MiB/s`。 |
| 常驻状态 | `sizeof(iutf8_decoder)=48` 字节；NFC 上下文 `16440` 字节，均低于 `32 KiB`。只读 ICU/Unicode 数据不计入单流上下文。 |
| 内存安全 | `make sanitize` 使用 ASan+UBSan 运行 3,338,387 项 C 检查；ASan CLI 还通过 288,241 个事件的逐字节模糊和 659 KB NFC 模糊。 |

## 快速运行

```bash
./run_tests.sh
```

该脚本只依赖 Python 3 标准库、C 编译器和本机 `libicuuc.so.74`，会自动：

1. 用 Make 构建 CLI 与 C 回归测试；
2. 运行全部 C 单元/全码点往返检查；
3. 生成边界字节、随机字节、Unicode/NFC 和 BOM 语料；
4. 执行固定块、逐字节、整块和确定性随机块差分；
5. 与 Python `unicodedata` 对照 NFC/BOM/错误分隔语义；
6. 运行 64 MiB 解码和 32 MiB NFC 基准；
7. 写入 `artifacts/unit-report.json`、`artifacts/event-equivalence-*.json`、
   `artifacts/nfc-parity-report.json`、`artifacts/benchmark-*.json` 和
   `artifacts/run-summary.json`。

也可以分步执行：

```bash
make all
make test
make bench
make sanitize
```

若使用用户目录中的本地 GCC wrapper，`run_tests.sh` 已把 `$HOME/.local/bin`
加入 `PATH`。直接运行 `make sanitize` 时，Make 会自动解析本地 `libasan`
运行库路径。

## CLI

```bash
# 输出 JSON Lines：码点边界、BOM 和错误偏移
./build/iutf8 events --chunk 1 input.bin
./build/iutf8 events --chunk 0 input.bin          # 整块
./build/iutf8 events --random-seed 20261210 input.bin

# 解码为原始合法 UTF-8；错误只报告、不替换
./build/iutf8 decode --chunk 4096 --normalize none \
  --report report.json input.bin -o output.bin

# NFC 规范化；所有切块模式输出相同字节
./build/iutf8 decode --chunk 1 --normalize nfc \
  --bom strip --report report.json input.txt -o nfc.bin

# BOM 作为 U+FEFF 保留
./build/iutf8 decode --bom pass --normalize nfc input.txt -o nfc-pass.bin

# 吞吐与状态大小 JSON
./build/iutf8 bench --bytes 67108864 --runs 7 --mode decode
./build/iutf8 bench --bytes 33554432 --runs 3 --mode nfc
```

`decode` 退出码：`0` 无错误；`1` 已恢复的解码错误（报告中仍有错误数组）；
`2` 参数或文件错误；`3` 处理/写入失败；`5` NFC 后端不可用。

事件 JSON 示例：

```json
{"type":"codepoint","offset":3,"end":4,"cp":65}
{"type":"bom","offset":0,"end":3,"cp":65279}
{"type":"error","offset":12,"end":15,"detected_offset":13,
 "code":"surrogate","bytes":"ed a0 80"}
```

## C API

核心解码器不依赖 ICU：

```c
#include "iutf8.h"

iutf8_decoder decoder;
iutf8_decoder_init(&decoder, IUTF8_BOM_STRIP_FIRST);

int on_event(void *user_data, const iutf8_event *event) {
    if (event->type == IUTF8_EVENT_CODEPOINT) {
        /* event->offset / event->end 是原始字节边界 */
    } else if (event->type == IUTF8_EVENT_ERROR) {
        /* event->offset 是坏序列起点，event->end 是恢复终点 */
    }
    return 0;
}

iutf8_decoder_feed(&decoder, chunk, chunk_len, on_event, NULL);
iutf8_decoder_finish(&decoder, on_event, NULL);
```

需要 NFC 时使用 `include/iutf8_nfc.h`：把 `iutf8_nfc_event_callback(nfc)`
作为解码器回调，并在每次 `feed` 后调用 `iutf8_nfc_pump(nfc, 0)`，最后调用
`iutf8_decoder_finish` 与 `iutf8_nfc_finish`。NFC 层会把原始事件继续转发给
`iutf8_nfc_options.event_callback`，并把规范化后的 UTF-8 字节交给
`output_callback`。

## 错误偏移约定

- `offset`：码点/BOM 起点，或本次错误所覆盖的最大确定性非法前缀起点。
- `end`：错误收费范围之后的第一个原始字节偏移，也是恢复扫描起点。
- `detected_offset`：第一个使序列判定无效的字节；例如 `ED A0 80` 的
  `offset=12`、`detected_offset=13`、`end=15`。
- 流末尾仍未完整到达的序列在 `finish` 时报告 `truncated`，不会提前在
  分块边界误报。
- 同一逻辑流无论以 1 字节、随机块还是整块送入，上述字段和事件顺序完全一致。

## 目录

- `include/iutf8.h`：严格增量 UTF-8 解码事件 API。
- `include/iutf8_nfc.h`：流式 NFC 包装 API。
- `src/iutf8.c`：DFA 风格状态机、块内合法序列快路径、错误恢复和编码工具。
- `src/iutf8_nfc_icu.c`：ICU 74 NFC 与边界安全批量冲刷。
- `src/iutf8_cli.c`：`events`、`decode`、`bench` 命令和 JSON 报告。
- `tests/test_iutf8.c`：333 万项检查，包括全部合法标量往返和切块等价。
- `run_all_tests.py`：无第三方 Python 包的一键验收与门禁。
- `artifacts/`：最近一次验收生成的 JSON 报告；大型切块工作文件默认放在
  `/tmp/iutf8-run-all`，可用 `IUTF8_WORK` 覆盖。

## 依赖

- 构建：C11 编译器与 Make；当前环境使用 GCC 13。
- NFC/CLI：运行时 `libicuuc.so.74`（Ubuntu 24.04 的 `libicu74`）。
- 测试对照：Python 3.12 标准库 `unicodedata`（Unicode 15.0.0）。
- 核心解码库本身只使用 C 标准库，不链接 ICU。
