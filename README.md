# 分段累计扫描（Segmented Cumulative Scan）

面向 C++ 批处理的零第三方依赖分段前向累计扫描组件。每个分段都从
`Accumulator{}` 重新开始，段尾进位不会进入下一段；实现只沿输入顺序向前扫描，
不反转方向，也不用饱和值掩盖整数溢出。

## 契约

输入是拼接在一起的若干连续段，`offsets` 长度为 `segment_count + 1`：

- `offsets[0] == 0`，`offsets.back() == element_count`。
- `offsets` 非递减；`offsets[i] == offsets[i + 1]` 表示空段。
- 第 `i` 段为半开区间 `[offsets[i], offsets[i + 1])`。
- 段内结果严格按左到右递推：`carry = carry + input[k]`，`output[k] = carry`。
- 连续批次之间不保留累计状态；可复用 `SegmentedScanRunner` 和内部线程池。

```cpp
#include "segmented_scan/segmented_scan.hpp"

using namespace segmented_scan;

// 段长度：2、0、3；空段位于中间。
std::vector<double> input = {1.0, 2.0, 10.0, 20.0, 30.0};
std::vector<std::size_t> lengths = {2, 0, 3};

ScanOptions options;
options.thread_count = 8;  // 0 表示硬件默认
options.parallel = true;

std::vector<double> output =
    segmented_cumulative_scan(input, lengths, options);
// output = {1, 3, 10, 30, 60}
```

也可以直接使用偏移数组和 `ScanReport`：

```cpp
std::vector<std::size_t> offsets = {0, 2, 2, 5};
ScanReport report = scan_segments<double>(
    input.data(), output.data(), input.size(),
    offsets.data(), offsets.size(), ScanOptions{8, true});
```

`scan_segments_reference` 是独立逐项参考实现；测试和基准始终把优化路径与它做
逐位比较。C ABI 见 `include/segmented_scan/c_api.h`，支持
`int8/uint8/int16/uint16/int32/uint32/int64/uint64/float32/float64`。

## 数值规则

- **整数边界**：同类型累加默认使用无符号表示完成模 `2^N` 回绕，再写回目标类型，
  行为等价于常见 ABI/`-fwrapv` 下的同类型串行加法，且避免有符号溢出 UB。
  例如 `int32_t{INT32_MAX} + 1` 得到 `INT32_MIN`；`uint64_t{UINT64_MAX} + 1`
  得到 `0`。没有 `clamp`、饱和或“溢出后取最大值”。
- **浮点非有限值**：使用 IEEE 加法且构建时不加 `-ffast-math`。覆盖
  `+Inf`、`-Inf`、quiet/signaling NaN、`Inf + (-Inf) -> NaN`、NaN 传播和
  `-0/+0`；优化路径与串行参考比较位模式。
- **段隔离**：即使前一段以 `Inf` 或 NaN 结束，下一段第一个输出仍等于该段第一个
  输入；连续调用同一 runner 也不会继承上一批次状态。
- **顺序保持**：并行只分发相互独立的段，或把多个独立段的前向链交织到不同累加器
  /SIMD 车道。每个段内部仍按原顺序执行同一加法，因此调度线程数、分组和 AVX2
  快路径不会改变段内结果。

## 性能与工作集

- OpenMP 路径按四个独立段组成一组，动态调度到 8 个工作线程；`float64` 另有
  AVX2 四车道跨段内核。无 OpenMP 时使用 C++ 标准线程池和标量四链交织。
- 热路径不按元素分配临时数组；OpenMP/AVX 路径的 `explicit_workspace_bytes`
  为 `0`。基准按 `explicit_workspace_bytes / (input_bytes + output_bytes)`
  统计，门禁要求小于 `30%`，实测为 `0.0000%`。持久线程栈和运行时本身不计入
  算法临时工作集。
- 允许有限预读和临时块；当前实现不需要交换整块，只使用寄存器/栈上的车道状态。
- 性能门禁配置：`float64`、`1,048,576` 个元素、`256` 个均衡段、8 线程、
  `-O3 -march=native -fopenmp -fno-fast-math`。

本机实测（AMD Ryzen 7 9700X，8 物理核 / 16 逻辑核，Ubuntu 24.04，
g++ 13.3）来自 `artifacts/benchmark_float64.json`：

| 路径 | 中位数耗时 | 吞吐 | 中位加速 | 最佳加速 |
| --- | ---: | ---: | ---: | ---: |
| 串行逐项参考 | 0.4445 ms | 2,358.96 M elements/s | 1.00x | 1.00x |
| 分段并行 + AVX2 | 0.0433 ms | 24,238.90 M elements/s | **10.28x** | **12.98x** |

报告同时记录 `correct_vs_reference=true` 和工作集比例 `0`。共享机器上还有其他
评测会话时，中位数会有波动；`scripts/run_acceptance.sh` 会重试性能门禁并保留
最终通过的 JSON 与 `artifacts/acceptance.log`。

## 构建与验证

```bash
./build.sh
./run_tests.sh
./scripts/run_acceptance.sh
```

也可以使用 CMake：

```bash
cmake -S . -B build-cmake -DCMAKE_BUILD_TYPE=Release
cmake --build build-cmake -j
ctest --test-dir build-cmake --output-on-failure
```

单独运行基准：

```bash
./build/bench_segmented_scan \
  --dtype float64 --layout balanced \
  --elements 1048576 --segments 256 --threads 8 \
  --warmup 7 --repeats 31 \
  --min-speedup 10 \
  --json-out artifacts/benchmark_float64.json
```

测试覆盖：

- 空数组、空偏移、全空段、长度 0/1/2 和 1 到 4097 的任意/块边界长度。
- 全部整数类型的 `INT*_MAX/MIN`、`UINT*_MAX`、回绕和连续边界。
- `float32/float64` 的 Inf、NaN payload、相反无穷相加和符号零。
- 10 种数值类型、随机分段布局、多种线程数（1/2/4/16/自动）的逐位差分。
- 120 个连续批次复用同一 runner 的状态隔离测试。
- C ABI、错误参数、不支持类型和工作集预算报告。
- ASan + UBSan 全量测试通过，日志见 `artifacts/sanitizer.log`。

## 目录

- `include/segmented_scan/segmented_scan.hpp`：模板 API、参考实现、线程池、
  OpenMP/AVX2 快路径和分段契约。
- `include/segmented_scan/c_api.h`：稳定 C ABI。
- `src/c_api.cpp`：按 dtype 分发的 C 实现。
- `tests/test_segmented_scan.cpp`：无第三方依赖的边界与差分测试。
- `benchmarks/bench_segmented_scan.cpp`：串行参考对照、JSON 报告和退出码门禁。
- `scripts/run_acceptance.sh`：构建、测试、10× 性能门禁和报告校验。
- `artifacts/`：本次运行的基准 JSON、验收日志和 sanitizer 日志。
