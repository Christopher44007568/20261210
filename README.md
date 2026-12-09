# crc32c-stream

零第三方依赖的流式 CRC-32C（Castagnoli，多项式反射值 `0x82F63B78`）C11
库。它面向任意分块、任意块边界、中途检查点、跨进程恢复、超长载荷和高吞吐
扫描；核心热路径不分配堆内存，也不缓存整段输入。

## 需求对照

| 交付要求 | 实现与验证 |
| --- | --- |
| 任意分块、块边变化不改变结果 | `crc32c_stream_update()` 直接处理任意 `length`；测试覆盖长度 `0..256` 的全部分割点、1–10000 字节边界序列、固定块模式和 256 组确定性随机切块。硬件与纯软件表回退各运行 543,713 项检查，全部通过。 |
| 续算状态与一次计算相同 | 流式上下文保存未做最终异或的原始 CRC 寄存器；任意前缀后恢复并续写，结果等于一次性 `crc32c_compute()`。`tests/test_crc32c.c` 覆盖 24 个切点和检查点重复序列化一致性。 |
| 跨进程恢复 | 32 字节检查点使用显式小端字段、版本、标志、字节偏移和 CRC-32C 完整性字段。`tests/integration.sh` 通过两次独立 CLI 进程完成“处理前缀 → 写检查点 → 新进程 seek 到偏移 → 续写”。 |
| 超长载荷 | `total_bytes` 为 `uint64_t`；集成测试创建 5 GiB + 1 字节稀疏文件，并在 4 GiB + 1 字节处建立检查点，验证超过 32 位偏移后仍一致。 |
| 最后不足一字不跳过 | x86_64 SSE4.2 路径先按 8 字节 CRC 指令处理，再依次处理 4、2、1 字节尾；非 x86/不支持 SSE4.2 时使用完整 256 项查表，逐字节覆盖。 |
| 扫描速度 ≥ 5 GB/s | AMD Ryzen 7 9700X / GCC 13 上，正式闸门的 64 B、4 KiB、16 KiB、64 KiB、1 MiB 分块和一次性接口中位吞吐为约 `14.3–14.5 GB/s`；结果见 `artifacts/benchmark.json`。 |
| 常驻资源 < 64 KB | 上下文 `sizeof(crc32c_stream_t)=24` 字节，检查点 32 字节，只读表 1024 字节；核心目标文件 text 约 3.6 KB，`src/crc32c.c` 和公共头没有堆分配调用。CLI 默认使用 16 KiB 有界读缓冲。报告见 `artifacts/memory-report.txt`。 |
| 损坏偏移与空输入状态稳定 | 空输入标准结果固定为 `00000000`，API 返回 `CRC32C_OK`。测试对 256 字节载荷的每个偏移翻转单 bit，断言 CRC 改变；对检查点 32 个字节逐字节破坏，恢复均返回定义范围内的错误码。CLI `verify` 校验失败稳定返回退出码 3，坏检查点返回 4。 |
| 重复拼接和不同初始状态不能混用 | 公共流式 API 固定 `initial=0xFFFFFFFF`、`xorout=0xFFFFFFFF` 约定；检查点只序列化原始寄存器和格式/校验信息，恢复时校验魔数、版本、尺寸、标志和完整性。测试明确证明把最终校验和当作原始状态续算会得到错误结果，而转换回原始寄存器后正确。 |
| 不得靠缓存整段输入换速度 | 库内没有输入缓冲或整段拼接；每次 `update` 立即消费指针区间。允许调用方使用任意小块；CLI/基准只持有固定大小读缓冲。 |

## 目录

```text
include/crc32c_stream.h       公共 C ABI、状态码和检查点常量
src/crc32c.c                  CRC32C 状态机、SSE4.2 运行时分派、表回退、检查点
src/crc32c_table.h            生成的 256 项反射 CRC 表
src/crc32c_cli.c              hash / checkpoint / resume / verify / version
src/bench_crc32c.c            分块吞吐基准和 JSON 报告
examples/stream_example.c     静态库链接、流式与检查点示例
tests/test_crc32c.c           54 万余项正确性、边界、损坏和契约检查
tests/integration.sh          独立进程恢复、空输入、损坏状态、5 GiB 场景
tests/reference_check.py      Python 独立 CRC32C 表预言机
scripts/run_checks.sh         干净构建、测试、集成、性能和内存报告
scripts/memory_report.sh      生成 artifacts/memory-report.txt
scripts/generate_crc32c_table.py
Makefile
```

## 构建与检查

```bash
make                  # 构建静态库、共享库、CLI、测试、基准和示例
make test             # 运行 SSE4.2 与 CRC32C_NO_HARDWARE 两个测试二进制
make benchmark        # 256 MiB、5 次计时并写 artifacts/benchmark.json
./scripts/run_checks.sh
```

`scripts/run_checks.sh` 会执行干净构建、双回退单元测试、Shell 跨进程集成、
Python 独立预言机、5 GB/s 性能闸门、极端小块压力报告和内存报告。

## 库 API

```c
#include "crc32c_stream.h"

crc32c_stream_t stream;
crc32c_checksum_t crc;

crc32c_stream_init(&stream);
crc32c_stream_update(&stream, chunk_data, chunk_len);
crc32c_stream_final(&stream, &crc);   /* canonical CRC-32C */

/* 一次性计算等价于 init + 任意 update + final。 */
crc32c_checksum_t fast = crc32c_compute(data, data_len);
```

中途持久化续算状态：

```c
uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
crc32c_stream_checkpoint(&stream, checkpoint, sizeof(checkpoint));

/* 另一个进程或之后的调用中： */
crc32c_stream_t resumed;
crc32c_stream_restore(&resumed, checkpoint, sizeof(checkpoint));
crc32c_stream_update(&resumed, next_chunk, next_len);
crc32c_stream_final(&resumed, &crc);
```

状态码包括 `CRC32C_OK`、参数错误、流状态错误、检查点尺寸/魔数/版本/校验和/
格式错误和不支持操作；`crc32c_status_string()` 返回稳定英文短描述。

已知标准向量：

```text
CRC-32C("123456789") = 0xE3069283
CRC-32C("")           = 0x00000000
```

## 命令行与跨进程恢复

```bash
./build/crc32c hash payload.bin
printf '123456789' | ./build/crc32c hash -
./build/crc32c verify payload.bin --expected e3069283

# 第一个进程只处理前 12345 字节并保存检查点。
./build/crc32c checkpoint payload.bin \
    --limit 12345 --output /tmp/cp.bin --chunk-size 4096

# 新进程恢复检查点，seek 到 12345，续写剩余字节。
./build/crc32c resume payload.bin \
    --checkpoint /tmp/cp.bin --chunk-size 4096
```

命名文件的 `hash` 输出为 `<8 位十六进制>  <path>`；标准输入和 `resume`
只输出 8 位十六进制。`verify` 成功返回 0，CRC 不匹配返回 3，检查点损坏
返回 4，用法错误返回 2，I/O 错误返回 7。

检查点线格式 v1 固定 32 字节、小端：

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 4 | magic `C32C` |
| 4 | 2 | version = 1 |
| 6 | 2 | header length = 32 |
| 8 | 4 | 原始 CRC 寄存器 `raw_state` |
| 12 | 4 | flags（bit0 = active） |
| 16 | 8 | 已处理字节数 |
| 24 | 4 | reserved = 0 |
| 28 | 4 | 前 28 字节的标准 CRC-32C |

## 性能说明

基准使用固定确定性数据，预热外执行多次并取中位数；吞吐按输入原始字节数
计算。当前机器的正式结果保存在 `artifacts/benchmark.json`，包含各块大小的
中位/最佳吞吐、校验和、上下文大小和闸门结果。`artifacts/stress-benchmark.json`
额外记录 1、7、8 字节/次的极端 API 粒度；这些路径受每次调用和状态往返
限制，但结果仍由正确性测试保证。真实扫描通常使用 4 KiB 以上块，本实现的
硬件路径在该区间稳定超过 14 GB/s。

在没有 SSE4.2 的 x86_64 或其他架构上，库自动使用内置查表实现；正确性约定和
检查点格式不变。
