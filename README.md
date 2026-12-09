# wasmflow — WebAssembly 二进制模块流校验器

零第三方依赖的 C++17 实现，用于按任意网络分片方式校验 WebAssembly
二进制模块。同一个模块无论整块送入、逐字节送入、固定小块还是随机切点
送入，成功结果、导入/导出清单、自定义节清单和首个错误的绝对偏移都保持
一致；所有长度和 LEB128 读取都先做边界检查，畸形长度不会导致越界。

## 一键验收

```bash
./run_acceptance.sh
```

该脚本依次执行：

1. `make -j` 构建 CLI、C++ 测试和性能工具；
2. 运行 1239 项 C++ 断言，覆盖手工模块、真实 WABT 夹具、切块等价、
   已知偏移和 500 组随机变异；
3. 运行 5 项 Python 标准库 CLI 契约测试；
4. 运行切块 JSON 差分，并用 WABT 1.0.42（若可用）校验仓库夹具；
5. 用 AddressSanitizer + UndefinedBehaviorSanitizer 重跑全部 C++ 测试；
6. 运行 64,596,037 字节、21,000 个函数体、43,008,000 条指令的性能/内存
   闸门，写入 `artifacts/benchmark-report.json`。

只运行测试：

```bash
./run_tests.sh
```

## CLI

```bash
# 结构化 JSON 报告；默认 64 KiB 喂入块
./build/wasmflow-validate validate --json tests/fixtures/rich.wasm

# 模拟逐字节到达
./build/wasmflow-validate validate --json --chunk-size 1 tests/fixtures/rich.wasm

# 从标准输入读取
cat module.wasm | ./build/wasmflow-validate validate --chunk-size 7 --json -

# 人类可读摘要
./build/wasmflow-validate validate tests/fixtures/rich.wasm
```

退出码：`0` 合法；`3` 模块被拒绝；`2` 参数或文件 I/O 错误。

JSON 中 `offset` 是稳定的主错误偏移，约定为“读取并确认出错的头部/操作码
之后的位置”，与 WABT 常见报告位置一致；`token_offset` 保留出错 token 的
起点。例如非法魔数报告 `offset=4`，错误版本报告 `offset=8`，未知节报告
节头结束位置，非法操作码报告操作码后一字节。所有偏移均相对完整模块起始。

## C++ API

```cpp
#include "wasmflow/wasm_validator.hpp"

wasmflow::Validator validator;
for (const auto& chunk : network_chunks) {
  if (!validator.feed(chunk.data(), chunk.size())) break;
}
if (validator.report().error_code == "OK") {
  validator.finish();
}

const wasmflow::Report& report = validator.report();
if (report.ok) {
  for (const auto& import : report.imports) {
    // module/name/kind/index
  }
  for (const auto& export_entry : report.exports) {
    // name/kind/index
  }
} else {
  std::cerr << report.error_code << " at " << report.offset
            << ": " << report.message << '\n';
}
```

`validate_bytes(data, size)` 和 `validate_vector(bytes)` 提供一次性入口；
`Validator::feed()` 可重复调用，`finish()` 执行 EOF 和跨节一致性收尾。

## 覆盖范围

| 需求 | 实现位置 | 验证 |
| --- | --- | --- |
| 魔数、版本和 8 字节头边界 | `src/wasm_validator.cpp` 的 `State::run` | 已知坏魔数/坏版本/截断头测试 |
| 分节边界与声明长度 | `src/sections.cpp` 的流式成帧循环 | 截断节、超长长度、节内尾随字节、切块测试 |
| ULEB/SLEB128、32/64 位溢出和非最短编码 | `src/wasm_validator.cpp` 的 `Cursor` | 5/10 字节边界、溢出、WABT 非最短节长夹具 |
| 自定义节 | `parse_custom`，校验名称 UTF-8 并跳过名称后任意载荷 | `rich.wasm` 的 `build.meta` 与 `name` 节 |
| 类型/导入/函数/表/内存/全局/导出节 | `src/sections.cpp` | 跨包导入清单、导出索引、重复导出名 |
| Start、Element、Code、Data、DataCount、Tag | `src/sections.cpp` | 富夹具和 proposal 夹具 |
| 函数体与指令流 | `src/function_body.cpp` | 4300 万指令基准、坏操作码/截断立即数/控制栈测试 |
| 多次跨节/跨索引引用 | 函数、类型、表、内存、全局、数据、元素、标签索引检查 | 多包导入 + 6 个导出 + call/call_indirect/bulk |
| 任意切块等价 | 同一绝对偏移游标和节长度成帧 | 1/2/3/7/64/4096 与 64 个随机种子 |
| 畸形长度不越界 | 所有读取前 `need/available` 检查，不按长度预分配 | ASan/UBSan 和 500 组变异 |
| 吞吐与工作集 | 顺序解析、紧凑缓冲、清单只保存必要字符串 | `artifacts/benchmark-report.json` |

函数体检查不是跳过式扫描：检查局部声明组、主操作码和 `0xFC/0xFD/0xFE/
0xFB` 前缀立即数形状、常量原始字节、内存参数、标签深度、`block/loop/if/
else/end/try/catch` 控制栈、`br_table` 向量，以及函数/类型/表/内存/全局/
局部/数据/元素/标签索引范围。仓库夹具还覆盖 bulk memory、reference types、
tail call、sign extension、saturating conversion、SIMD、threads 原子操作和
基础异常标签。GC `0xFB` 前缀目前返回明确的 `UNSUPPORTED_FEATURE`，不会
假装跳过；题目核心 MVP/常用模块路径不受影响。

## 性能与内存

当前容器（Ubuntu 24.04、GCC 13、16 CPU）上的正式报告：

- 输入模块：`64,596,037` 字节；
- 结构：`21,000` 个函数，每个函数 `1024` 个 `i32.const`，共
  `43,008,000` 条计数指令；
- 64 KiB 喂入块、5 轮 best：`486.48 MB/s`（约 `463.94 MiB/s`），
  远高于 `120 MB/s` 门槛；
- 解析器自计工作集：`67,329,613` 字节，比例 `1.0423x`，低于 `1.25x`；
- 对写出的 62 MiB 文件使用 CLI 64 KiB 读取时，`/usr/bin/time -v`
  测得峰值 RSS 约 `68,616 KiB`；
- 同一大模块按 1 字节切块也能完成全部函数体检查，JSON 语义字段与大块
  模式完全一致；`parser_bytes` 仅因 vector 容量增长策略略有差异，不参与
  正确性/偏移契约。

复现性能报告：

```bash
make bench
# 或自定义规模并写出模块文件
./build/wasmflow-bench --functions 21000 --instr 1024 \
  --chunk 65536 --runs 5 \
  --report artifacts/benchmark-report.json \
  --write-module /tmp/dense.wasm
```

## 目录

```text
include/wasmflow/wasm_validator.hpp   公共 C++ API 与 Report
src/validator_internal.hpp            游标、错误、内部模型
src/wasm_validator.cpp                LEB/UTF-8/JSON/Validator 生命周期
src/sections.cpp                      流式分帧和所有节解析
src/function_body.cpp                 函数体指令/控制栈/引用检查
src/main.cpp                          CLI
tools/bench.cpp                       密集合法模块生成与性能/内存闸门
tools/differential_check.py           切块 JSON 与 WABT 差分
tests/test_validator.cpp              1239 项 C++ 回归/变异测试
tests/test_cli.py                      Python CLI 契约测试
tests/fixtures/rich.wat/.wasm         多包导入、导出、自定义、bulk 富模块
tests/fixtures/features.wat/.wasm     SIMD/原子/多内存/标签特性模块
scripts/check.sh                      完整验收
run_tests.sh                          构建 + C++/Python 测试
run_acceptance.sh                     scripts/check.sh 入口
Makefile                              all/test/sanitize/bench 目标
```

## 差分 Oracle

开发时使用 WABT 1.0.42 的 `wat2wasm`/`wasm-validate` 生成和校验夹具。
`tools/differential_check.py` 会优先使用 `WASM_VALIDATE`、PATH 中的
`wasm-validate` 或 `/tmp/wabt/bin/wasm-validate`；找不到 WABT 时仍执行
所有切块 JSON 等价检查并跳过外部 Oracle。仓库交付本身不依赖 WABT、
Node、Rust 或任何第三方库。

Repository initialized for 20261210.
