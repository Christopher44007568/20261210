# rectsum2d：精确二维累计区域与批量矩形查询组件

`rectsum2d` 是从零实现的二维前缀和（2D cumulative prefix）与批量矩形求和组件。核心使用 Rust 2021 编写，零第三方 crate；通过稳定 C ABI 暴露给 Python `ctypes`。Python 层只使用标准库，另附任意精度纯 Python 参考后端。

## 一键验收

```bash
./run_acceptance.sh
# 等价于：
python3 run_all_tests.py
```

入口会依次执行：

1. `cargo test --release --all-targets`：5 个 Rust 集成测试，覆盖语义、溢出、奇数形状、重复顺序和并行分片。
2. `cargo build --release --lib --bins`：生成 `target/release/librectsum2d.so`、`rectsum-acceptance`、`rectsum-bench`。
3. Python `unittest`：10 个测试，使用 Python 任意整数作为高精度参考。
4. `target/release/rectsum-acceptance`：边界/溢出/尾块冒烟、随机差分、20 倍构建加速、50M queries/s 和内存闸门，写入 `artifacts/acceptance-report.json`。
5. `target/release/rectsum-bench`：输出完整性能 JSON 到 `artifacts/benchmark-report.json`。

仅构建原生库：

```bash
./build.sh
```

单独运行基准：

```bash
cargo run --release --bin rectsum-bench -- --json artifacts/benchmark-report.json
cargo run --release --bin rectsum-acceptance -- --report artifacts/acceptance-report.json
```

环境：Ubuntu 24.04、Rust 1.100、Python 3.12、AMD Ryzen 7 9700X；不需要网络、NumPy、pytest 或第三方 Rust 依赖。

## 语义契约

- 矩阵按行优先存储：`A[y * cols + x]`。
- 矩形坐标顺序固定为 `(y0, x0, y1, x1)`，语义是半开区间 `[y0, y1) × [x0, x1)`。
- 交换端点不会错位：查询内核先取 `min/max` 规范化，因此 `(0,0,2,3)` 与 `(2,3,0,0)` 完全等价。
- 任一边长为 0 时返回 `0`，包括 `y0 == y1`、`x0 == x1`、越界尾边界等空矩形。
- 合法边界满足 `0 <= y0 <= y1 <= rows`、`0 <= x0 <= x1 <= cols`；非法坐标返回错误码或 Python 异常，不做截断猜测。
- Python `query_inclusive((top, left, bottom, right))` 表示闭区间单元格索引，内部转换为 `[top, bottom+1) × [left, right+1)`，可正确包含最后一行/列。
- 批量结果严格按输入顺序写出；重复矩形得到重复结果，查询过程不修改句柄或输入。
- Rust/C 构建接口接收 `const` 切片/指针；Python 嵌套列表先复制到 `array`/ctypes 原生缓冲。测试会 deep-copy 矩阵并校验字节快照，确认调用后输入不变。

## 精确数值策略

- 原生输入支持有符号 `i32` 与 `i64` 单元格。
- 构建时先尝试紧凑 `i64` 前缀路径，并用 `i128` 检查每个累计角点；若任何前缀值超出 `i64`，自动重建为 `i128` 前缀。
- 矩形公式始终以 `i128` 计算：

  `sum = P[y1][x1] - P[y0][x1] - P[y1][x0] + P[y0][x0]`

- Python `RectSum2D.query()` 通过 C ABI 读取 16 字节小端 `i128`，解码为 Python `int`，可精确表示超过 `i64` 的区域总计。
- `query_i64()` 对结果做范围检查；超出 `i64` 时抛出 `OverflowError`，不会静默截断。
- `python/rectsum2d/exact.py` 提供纯 Python 任意精度前缀后端，可处理 `10**100` 这类超出原生单元格范围的值；它是正确性兜底/参考，不承担 50M/s 性能目标。
- 所有随机测试都与独立朴素累加器或 Python 任意整数参考逐项比较；平均值正确但单个边界错误也会导致测试失败。

## 高性能实现

- 标准二维前缀把每次查询降为 4 次角点读取和常数次加减，不存在缩略图或近似采样。
- 前缀步长包含边界列，并把 stride 向上对齐到 8 个累加器项：`i64` 行起点 64 字节对齐、`i128` 行起点 128 字节对齐。最多增加 7 列填充，只用于连续访问，不参与坐标公式。
- 构建按行维护行内累计，再与上一行前缀相加；顺序写当前行、顺序读上一行。
- 热循环在坐标校验后使用无边界检查指针，并对未来约 24 个查询的四个角点发射 x86 `prefetch`，掩盖大矩阵随机角点访问延迟。
- 大批量 `i64` 查询在数量 ≥ 131072 时按连续区间分片到最多 8 个线程；每个分片复用同一精确串行内核，输出按原顺序拼接。奇数查询数由 `div_ceil` 和最后一个尾块自然处理。
- 奇数矩阵形状（如 `33×17`、`1001×1003`）、奇数批量数（1、3、63、65、127、129、200000 等）均有测试。

## 实测闸门（最近一次完整验收）

报告文件：`artifacts/acceptance-report.json` 与 `artifacts/benchmark-report.json`。机器负载会使数值波动；验收程序以本次运行的中位数和 JSON 退出码为准。

| 要求 | 闸门 | 实测代表值 |
| --- | ---: | ---: |
| 高精度一致性 | 所有差分/边界测试通过 | Rust 5 项 + Python 10 项全部通过；11 组奇数形状各 256 次随机差分 |
| 查询吞吐 | ≥ 50,000,000 queries/s | 最终 `artifacts/benchmark-report.json`：1024×1024 缓存批 5M 查询中位数约 303M/s（i128 路径约 263M/s）；4096² 大矩阵 1M 查询串行预取约 73M/s、并行约 111M/s |
| 构建相对逐查询累加 | ≥ 20× | 4096² 前缀构建中位数约 53ms/317M cells/s；16,384 个大矩形累计访问 11.90B cells，朴素约 2.32s，稳定中位数构建口径端到端加速约 43.4× |
| 峰值内存 | ≤ 1.2 ×（输入+结果） | 完整批负载：8MiB 矩阵 + 305.2MiB 矩形坐标 + 152.6MiB 结果，分母 465.8MiB；进程 VmHWM 约 483.2MiB，比值 1.037 |

内存口径说明：批量查询的“输入”包括矩阵和矩形坐标数组，“结果”是每个矩形的 `i64` 输出。上述闸门使用 Linux `/proc/self/status` 的 `VmHWM` 与这些实际字节数计算。该负载中引擎保留的前缀表仅 8.07MiB，相对“矩阵+结果”字节数的结构开销为 5.0%。JSON 同时保留 `memory_ratio_matrix_result` 作为只计矩阵和结果、不计矩形坐标的补充观测；标准批量 I/O 闸门使用 `memory_ratio_all_io`。

> 批量验收运行期间机器上还有同批次任务；最终 `artifacts/acceptance-report.json` 中 4096² 串行预取中位数约 77M/s、并行约 114M/s，所有闸门均通过。单次构建计时可能受调度影响，因此构建加速闸门使用 7 次构建的中位数，而不是某一次分配样本。

## Python 使用示例

```python
from rectsum2d import RectSum2D

matrix = [
    [1, 2, 3],
    [4, 5, 6],
]

with RectSum2D(matrix) as rs:
    # 半开区间 [0, 2) x [0, 3)
    print(rs.query_one((0, 0, 2, 3)))          # 21

    # 交换端点等价；重复查询保持顺序
    print(rs.query([
        (0, 0, 1, 1),
        (1, 2, 2, 3),
        (2, 3, 0, 0),
        (1, 2, 2, 3),
    ]))                                        # [1, 6, 6, 6]

    # 闭区间单元格索引
    print(rs.query_inclusive((0, 0, 1, 2)))   # [21]

    # 需要 i64 原生结果数组时使用；超出 i64 会抛 OverflowError
    values = rs.query_i64([(0, 0, 2, 3)])
```

超大任意整数可使用纯 Python 后端：

```python
from rectsum2d.exact import ExactRectSum2D

with ExactRectSum2D([[10**100, -10**100]]) as exact:
    print(exact.query_one((0, 0, 1, 2)))      # 0
```

## C ABI

核心导出位于 `src/c_api.rs`：

- `rectsum_build_i64(data, len, rows, cols, err, err_len) -> handle`
- `rectsum_build_i32(...)`
- `rectsum_query_i64(handle, rects, count, out_i64) -> code`
- `rectsum_query_i128_le(handle, rects, count, out_bytes, out_len) -> code`
- `rectsum_free(handle)`
- `rectsum_prefix_bytes(handle)`、`rectsum_accumulator_width(handle)`、`rectsum_version()`

`Rect` 为 `#[repr(C)]`，字段顺序 `y0:i32, x0:i32, y1:i32, x1:i32`。返回码：`0` 成功，`-1` 坐标/空指针参数错误，`-2` i64 结果溢出，`-3` 长度或输出缓冲不匹配。

## 目录

- `src/core.rs`：矩形语义、自动宽窄前缀、四个角点热循环、预取和并行批处理。
- `src/c_api.rs`：稳定 C ABI。
- `src/reference.rs`：Rust 朴素逐单元格参考。
- `src/benchmark.rs`：确定性数据生成、计时、内存记账和 JSON 报告。
- `src/bin/acceptance.rs`：边界/溢出/尾块冒烟与硬性闸门。
- `src/bin/bench.rs`：基准命令行。
- `tests/correctness.rs`：Rust 差分、溢出、顺序和并行测试。
- `python/rectsum2d/`：`ctypes` 绑定、Python 高精度参考和任意精度后端。
- `python/tests/test_rectsum.py`：Python 回归与不变性测试。
- `run_all_tests.py`、`run_acceptance.sh`、`acceptance.py`、`build.sh`：统一入口。
- `artifacts/`：验收与基准 JSON 报告。
