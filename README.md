# base64-batch

零第三方 Rust 依赖的高吞吐、严格 Base64 批量编解码组件，并保留纯标准库 Python 批量入口。Rust 核心同时提供库 API、C ABI、CLI、任意分块状态机、基准和验收程序；Python 包通过 `ctypes` 直接加载同一个 release `cdylib`。

## 需求对照

| 要求 | 实现与验证 |
| --- | --- |
| 标准与 URL 变体逐字节正确 | `src/alphabet.rs` 定义两套 256 字节解码表和 64 字符编码表；Rust/Python 测试对照 RFC 向量与 Python `base64` |
| 缺失填充 | `PaddingPolicy::{Required, AllowMissing}`；默认接受规范的无填充 2/3 字符尾，`required` 则在 EOF 报告 `MissingPadding` |
| 非法尾位 | `TailPolicy::Strict` 检查 `XX==` 第二字符低 4 位、`XXX=`/无填充 3 字符尾最后字符低 2 位；可切换 `Lenient` |
| 非法字符不跳过 | 热路径逐字节查映射；空白、`?`、错误字母表符号均返回 `InvalidCharacter` 和全局偏移 |
| 空输入 | 编码/解码空字节返回空 `Vec`，FFI 接受空指针/零长度 |
| 超大输入 | 64 MiB 基准、两个 32 MiB 标准/URL 往返、8 MiB 分配计数测试；输出始终是单个连续缓冲 |
| 错误位置不随块大小变化 | `ChunkDecoder` 只保留最多 3 字节状态；`tests/chunk_equivalence.rs` 对 388 个语料比较 1–64 固定块、随机切点和 256 KiB 变异流 |
| 编码/解码 ≥ 2.5 GB/s | 本机 release 验收中位数编码 `4.563 GB/s`、解码 `5.097 GB/s`；64 MiB 基准核心口径标准为 `4.543/5.117 GB/s`、URL 为 `4.577/5.108 GB/s`；256 MiB 仍为 `4.510/5.101 GB/s` |
| 额外内存 ≤ 输入+输出的 2% | `_into` 热路径调用期间零堆分配；静态表与分块状态约 697 B；8 MiB 负载的 2% 预算为 391,468 B |
| 不拆成大量小结果对象 | 整块 API 一次分配一个输出 `Vec`；分块 API 也追加到同一个输出 `Vec`，分块只影响输入切点 |
| 往返字节不得变化 | 14 个 Rust 测试和 8 个 Python 测试全部通过；随机长度 0–512、随机切割、8 MiB/32 MiB/64 MiB 级负载均做逐字节比较 |

## 一键验收

```bash
./run_acceptance.sh
```

该脚本依次执行：

1. `cargo fmt --all -- --check`
2. `cargo clippy --all-targets --release -- -D warnings`
3. `cargo test --release --all-targets`
4. `PYTHONPATH=python python3 -m unittest discover -s python/tests -v`
5. `cargo build --release --lib --bins`
6. `target/release/base64-acceptance`
7. `scripts/bench.sh`（标准与 URL 两套 64 MiB 基准，`--assert-gate`）

最新一次完整运行退出码为 `0`，日志在 `artifacts/final-acceptance.log`，机器可读报告：

- `artifacts/acceptance-report.json`
- `artifacts/benchmark-report.json`
- `artifacts/benchmark-url-report.json`

仅运行测试：

```bash
./scripts/test.sh
```

仅构建：

```bash
./scripts/build.sh
```

## Python 批量入口

Python 层只使用标准库 `ctypes`、`argparse`、`unittest`，不依赖 NumPy、PyO3 或网络 crate。先构建 Rust release 库：

```bash
cargo build --release --lib
```

根目录入口支持标准输入/输出和多文件目录批处理：

```bash
# 管道：标准字母表、规范填充
printf 'hello' | python3 batch_base64.py encode
printf 'aGVsbG8=' | python3 batch_base64.py decode

# URL 变体、无填充；批量处理目录
python3 batch_base64.py encode \
  --variant url --no-padding \
  --input-dir raw_files --output-dir b64_files

python3 batch_base64.py decode \
  --variant url --padding allow-missing --tail strict \
  --input-dir b64_files --output-dir decoded_files

# 也可作为模块运行
PYTHONPATH=python python3 -m base64_batch encode -i input.bin -o input.b64
```

目录批处理命名规则：

- `report.bin` → `report.bin.b64`
- `report.bin.b64` → `report.bin`
- `report.bin.b64url` → `report.bin`
- 其他解码输入 → `<name>.decoded`

Python API：

```python
from base64_batch import encode, decode

encoded = encode(b"hello", variant="standard", padded=True)
decoded = decode(encoded, variant="standard", padding="required", tail="strict")

url_no_pad = encode(b"hello", variant="url", padded=False)
assert decode(url_no_pad, variant="url", padding="allow-missing") == b"hello"
```

原生库查找顺序由 `python/base64_batch/_native.py` 定义，也可用 `BASE64_BATCH_LIB=/path/to/libbase64_batch.so` 覆盖。若原生库不存在，CLI 会明确提示运行 `scripts/build.sh`。`--backend stdlib` 保留 Python `base64` 参考后端，用于对照和降级；性能闸门使用 native 后端。

## Rust API

```rust
use base64_batch::{decode, decode_chunked, encode, DecodeOptions, PaddingPolicy, TailPolicy};

let input = b"hello base64";
let encoded = encode(input);              // 标准字母表，规范填充
let decoded = decode(&encoded)?;         // 默认：标准 + 接受规范缺填充 + 严格尾位
assert_eq!(decoded, input);

let strict_rfc = DecodeOptions::strict_standard();
let decoded = base64_batch::decode_with_options(&encoded, strict_rfc)?;

let url_opts = DecodeOptions::url_allow_missing();
let url_encoded = base64_batch::encode_url(input);
let decoded = decode_chunked(&url_encoded, url_opts, 4096)?;

let force_required = DecodeOptions {
    padding: PaddingPolicy::Required,
    tail: TailPolicy::Strict,
    ..DecodeOptions::default()
};
let _ = base64_batch::decode_with_options(b"Zg", force_required); // MissingPadding @ 2
# Ok::<(), base64_batch::DecodeError>(())
```

需要把结果写入调用方缓冲时使用 `encode_into` / `decode_into`；Python C ABI 也使用这两个内核。C ABI 状态结构为：

```c
typedef struct { int32_t code; size_t offset; } B64Status;
int64_t b64_decode(const uint8_t *input, size_t input_len,
                   uint32_t variant, uint32_t padding, uint32_t tail,
                   uint8_t *output, size_t output_capacity, B64Status *status);
```

错误码定义在 `src/error.rs`，`0` 表示成功，非零码与 `ErrorKind` 对应。

## 语义与错误偏移

- 标准字母表：`A–Z a–z 0–9 + /`，填充字符 `=`。
- URL 字母表：`A–Z a–z 0–9 - _`，填充仍为 `=`；严格 URL 模式不把 `+`、`/` 当作 URL 字符。
- 合法完整量子 `XXXX` 输出 3 字节。
- 规范尾量子：`XX==` 输出 1 字节，`XXX=` 输出 2 字节。
- `AllowMissing` 接受去掉末尾 `=` 后仍满足规范尾位的 `XX`、`XXX`。
- 严格尾位检查拒绝未使用位非零的尾量子，例如 `Zh==`（偏移 `1`）和 `Zm9=`（偏移 `2`）。
- 非法字符错误指向第一个非法字节的全局偏移；结构类 EOF 错误指向 `input.len()`；填充后残留数据指向第一个多余字节。
- 任意分块路径与整块路径共享 `decode_quad` / `decode_tail` 规则；`ChunkDecoder` 的全局位置计数器保证切点不改变偏移。

## 性能与内存口径

基准环境为本机 AMD Ryzen 7 9700X、16 逻辑 CPU、Ubuntu 24.04、Rust 1.100.1、`release` profile（`opt-level=3`、`lto="thin"`、`codegen-units=1`）。基准负载使用确定性伪随机字节，并把原始长度调整为 3 的倍数，使主路径全部是完整 3→4 量子；尾量子和异常路径由验收/测试覆盖。

`scripts/bench.sh` 使用 64 MiB 原始输入（实际 `67,108,863` 字节），编码输出 `89,478,484` 字节，2 次预热、7 次中位数。正式闸门测量预分配连续输出缓冲上的 `encode_into` / `decode_into`，并开启全部字符、填充和尾位检查：

| 方向 | 标准字母表中位数 | URL 字母表中位数 | 闸门 |
| --- | ---: | ---: | ---: |
| 编码（按输入字节） | `4.543 GB/s` | `4.577 GB/s` | `2.500 GB/s` |
| 解码（按编码输入字节） | `5.117 GB/s` | `5.108 GB/s` | `2.500 GB/s` |

256 MiB 负载（`artifacts/benchmark-256m.json`、`artifacts/benchmark-256m.log`）的核心中位数仍为编码 `4.510 GB/s`、解码 `5.101 GB/s`。`artifacts/benchmark-report.json` 同时记录一次性 `Vec` API 的分配路径数字；该路径包含每次调用的输出向量分配/页建立，而闸门和 Python/FFI 热路径口径对应编解码内核与调用方缓冲边界。验收程序的 63 MiB 五次中位数为编码 `4.563 GB/s`、解码 `5.097 GB/s`。

内存方面，核心热循环只使用静态字母表和常数状态，没有为每个量子创建对象。`tests/memory_budget.rs` 用计数分配器证明 `encode_into`、`decode_into` 在已分配 I/O 缓冲上调用时零堆分配；`ChunkDecoder` 也只有一个输出 `Vec` 和 4 字节暂存。额外静态/状态约 697 B，远低于 2% 预算。

## 目录结构

```text
Cargo.toml
batch_base64.py                  # 仓库根 Python 批量入口
run_acceptance.sh                # 一键完整验收
scripts/
  build.sh
  test.sh
  bench.sh
src/
  lib.rs                         # 公共 API 导出与性能/内存常量
  alphabet.rs                    # 标准/URL 表、选项枚举
  error.rs                       # 稳定错误类别、码和全局偏移
  encode.rs                      # 展开式编码内核与精确长度
  decode.rs                      # 严格解码、尾位检查、快速/标量路径
  stream.rs                      # 任意分块 ChunkDecoder
  ffi.rs                         # Python ctypes 使用的 C ABI
  bin/base64_batch.rs            # Rust CLI / 多文件批处理
  bin/bench.rs                    # 吞吐基准与 JSON 报告
  bin/acceptance.rs               # 验收闸门与 JSON 报告
tests/
  correctness.rs                 # 向量、语义、随机与大负载
  chunk_equivalence.rs           # 块大小/随机切点/错误偏移等价
  memory_budget.rs               # 分配计数与 2% 内存预算
python/
  batch_base64.py                # 包旁入口
  base64_batch/
    __init__.py
    __main__.py
    _native.py                   # ctypes 绑定
    cli.py                       # Python 批量 CLI 与 stdlib 后端
  tests/test_entry.py            # Python 差分、FFI 错误和 CLI E2E
artifacts/                      # 验收/基准 JSON 与日志
```

## 实现说明

- 编码热循环一次展开 4 个 3→4 量子，独立组之间无数据依赖；尾段单独处理填充和无填充长度。
- 解码快速内核一次展开 8 个四字符量子，先查 256 项映射并按顺序返回首个非法偏移，再做整数位打包。遇到 `=` 或复杂填充时回退到与分块解码器相同的 `decode_quad` / `decode_tail` 严格状态机，避免两条语义路径漂移。
- 所有输入字节都经过字母表验证；性能来自展开、表查找、连续写入和减少分支，不来自跳过字符验证或忽略尾位。
- Rust 代码通过 `cargo fmt`、`cargo clippy --all-targets --release -D warnings`；Python 测试仅使用标准库。

Repository initialized for 20261210.
