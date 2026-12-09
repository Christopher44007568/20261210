# maskattn：变长掩码注意力打分与在线归一化

`maskattn` 是一个零第三方依赖的 C++17 组件，实现批量多头注意力的 QK 打分、掩码处理和 softmax 归一化。它同时提供完整中间矩阵参考路径和按 key 块在线整理的 tiled 路径；两条路径使用相同的变长长度、显式掩码、因果掩码和全遮行语义。

默认张量布局为紧凑行主序：

- `q: [batch, heads, query_max, head_dim]`
- `k: [batch, heads, key_max, head_dim]`
- `weights: [batch, heads, query_max, key_max]`

`query_lengths[b]` 和 `key_lengths[b]` 描述每条序列的有效前缀；长度之后的 query 行和 key/padding 位置输出为零，不参与最大值、指数和或归一化。可选 `keep_mask` 中 `1` 表示可见；`mask_per_head=true` 时形状为 `[B,H,Q,K]`，否则为 `[B,Q,K]` 并在 head 间广播。`causal=true` 时额外禁止 `key > query`。

## 需求映射

| 题面要求 | 实现位置与验证 |
| --- | --- |
| 长短不一序列、分块头和有限数值范围 | `include/maskattn/mask_attention.hpp` 的 `Options` 与 `src/mask_attention.cpp` 的 `queryLength`、`keyLength`、`visibleKey`；测试覆盖 `B=8` 个不同 key 长度、`D=1/3/16/64`、随机有限值和 `±1e4` 边界值。 |
| 与完整参考差距小于百万分之一 | `tests/test_mask_attention.cpp` 用独立 double 参考逐项对拍；常规随机用例最大绝对误差约 `6.66e-8`，百万级元素大随机用例约 `1.46e-7`，均小于 `1e-6`。当前回归共 `2,378,922` 项检查。 |
| 全遮位置保持有限 | 全遮行不做 `exp(-inf)/0`，直接写零并计数；测试检查所有输出均为 `isfinite`，全遮行和为零。 |
| 分块变化不改变元素顺序 | 输出始终按固定 `[B,H,Q,K]` 坐标写入；测试枚举 block `1,2,3,5,7,16,31,64,97,128,256` 和奇数尾块，与 double 参考及默认块比较，最大块间差异低于 `1e-6`。 |
| 不得漏掉尾块 | key 块数按 `ceil(key_len/key_block)` 计算，最后一块使用 `min(key_len, key_begin+block)`；长度 `1,2,3,7,31,65,257` 和 block 大于长度的情况均有回归。 |
| 填充 token 不计入归一化 | `key >= key_lengths[b]` 一律不可见；测试把 padding K 写成极端有限值，并断言这些坐标权重严格为零、行和仍为 1。 |
| 遮罩外出现权重即失败 | 长度、显式掩码和因果条件统一经过 `visibleKey`；每个不可见坐标都被断言为精确 `0.0f/0.0`。 |
| 比完整中间矩阵路径快 3 倍 | `bench/bench_mask_attention.cpp` 与 `tools/acceptance.py` 使用固定 `4×8×256×2048×64` 负载、11 次中位数；最近一次完整一键验收为 tiled `44.6 ms`、full `253.3 ms`，约 `5.68x`；本机多次运行在约 `4.2–5.9x` 之间。 |
| 资源峰值低于完整路径 60% | 完整路径同时持有输出矩阵和 `N` 个中间分数；tiled 路径只持有输出和每 worker 一个 key tile、少量块最大值。验收逻辑峰值比约 `0.500`，独立进程 `ru_maxrss` 比约 `0.573`。 |
| 允许在线整理中间数据 | tiled 路径在 key 块内计算块最大值和相对指数，先把块相对权重写入输出，再用块最大值到全局最大值的校正因子和最终分母统一归一化；不保存完整 score 矩阵。 |

## 一键验证

```bash
./run_tests.sh
```

该脚本执行干净增量构建、C++ 回归测试和性能/内存门禁，并生成：

- `artifacts/unit-test.log`：全部断言输出。
- `artifacts/acceptance.json`：测试后基准指标和门禁结果。
- `artifacts/bench-tiled.json`、`artifacts/bench-full.json`：两个独立基准进程的原始 JSON。
- `artifacts/bench-tiled.log`、`artifacts/bench-full.log`：基准控制台输出。

也可以分步运行：

```bash
make test
make bench
make sanitize
python3 tools/acceptance.py
```

`make sanitize` 使用 GCC 13 的 AddressSanitizer + UndefinedBehaviorSanitizer 运行同一套回归。当前环境为 AMD Ryzen 7 9700X、Ubuntu 24.04、GCC 13.3，构建参数为 `-std=c++17 -O3 -Wall -Wextra -Wpedantic -march=native -pthread`。

性能门禁固定使用 float API 和上述大负载。库本身默认 `threads=1`，保证单线程结果可复现；验收脚本通过 `MASKATTN_BENCH_THREADS` 把 tiled 路径的独立 `(batch, head)` 平面并行到本机逻辑 CPU 数（当前为 16），完整矩阵参考路径保持串行，作为题面要求的“完整中间矩阵路径”基线。需要改变并行度时可设置：

```bash
MASKATTN_BENCH_THREADS=8 python3 tools/acceptance.py
```

## C++ API 示例

```cpp
#include "maskattn/mask_attention.hpp"

maskattn::Options options;
options.batch = 2;
options.heads = 4;
options.query_max = 128;
options.key_max = 512;
options.head_dim = 64;
options.key_block = 64;
options.threads = 4;
options.query_lengths = query_lengths.data();  // int[batch]
options.key_lengths = key_lengths.data();        // int[batch]
options.keep_mask = mask.data();                 // 可选，uint8_t[B,H,Q,K]
options.mask_per_head = true;
options.causal = false;

maskattn::Result result = maskattn::computeWeightsFloat(
    options, q.data(), k.data(), weights.data(),
    maskattn::Method::TiledOnline);

if (!result.ok) {
    throw std::runtime_error(result.message);
}

// result.all_masked_rows 是输出零行的数量；这些行仍然全部有限。
```

double 输入可直接调用 `computeWeightsDouble`。`Options::scale <= 0` 时使用标准 `1 / sqrt(head_dim)`；也可以显式传入缩放系数。

## 实现要点

完整矩阵路径 `Method::FullMatrix` 先分配 `B*H*Qmax*Kmax` 个分数，逐元素计算缩放点积，然后对每个有效 query 行执行稳定最大值、指数、行和与除法。它是测试和性能对比使用的完整中间矩阵参考。

Tiled 在线路径按 key block 扫描：

1. 只计算当前块的分数，并跳过长度/掩码/因果不可见位置。
2. 求块最大值 `m_b`，计算 `exp(s - m_b)` 并写入固定输出坐标。
3. 用在线最大值递推全局 `m` 和分母 `l`，合并旧块与当前块的尺度。
4. 全部块完成后，用 `exp(m_b - m_final) / l` 校正每个块的相对权重。
5. 全遮行保持输出零；未使用的 query 行和不可见 key 坐标也保持零。

该递推不改变输出坐标顺序。不同 block 大小只改变块边界和浮点求和/校正顺序；测试要求其结果仍满足同一 `1e-6` 精度门。多线程只拆分互不相交的 `(batch, head)` 输出平面，每个平面内部仍是确定性的分块递推；测试验证 1 线程与 4 线程 double 输出逐元素相等。

## 目录

- `include/maskattn/mask_attention.hpp`：公共 C++17 API、选项和内存统计。
- `src/mask_attention.cpp`：点积、掩码谓词、完整矩阵路径、在线分块路径和线程调度。
- `tests/test_mask_attention.cpp`：独立 double 参考、随机差分、边界/尾块/填充/全遮行/顺序/线程/内存测试。
- `bench/bench_mask_attention.cpp`：可配置基准和 JSON 报告。
- `tools/acceptance.py`：分别运行 tiled/full 基准并执行速度、逻辑内存和 RSS 门禁。
- `run_tests.sh`：一键构建、测试和验收。
- `Makefile`：库、测试、基准、sanitizer 和清理目标。
