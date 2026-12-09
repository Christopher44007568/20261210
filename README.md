# Elias-Fano 单调倒排表组件

纯 Python 包 `elias_fano` 实现精确的 Elias-Fano 单调倒排表，支持构建、顺序遍历、
随机成员查询、重复度查询、序列化和相邻表合并。热路径使用随仓库构建的紧凑 C
内核（`elias_fano/_ef_core.c`），并保留逐位一致的纯 Python 回退；没有第三方依赖。

## 验收结果

在当前容器（Ubuntu 24.04、Python 3.12.3、AMD Ryzen 9700X）上运行
`python3 acceptance.py`，结果写入 `artifacts/acceptance_report.json`：

- 13 个 `unittest` 用例全部通过，另有 60 组随机参考集合与 5 类边界场景。
- 2,000,000 个 32 位文档号、160,000 个混合命中/未命中查询、7 轮重复计时：
  - EF 编码 3,262,186 字节；原始 `uint64_t` 列表为 16,000,000 字节。
  - 压缩比 **0.2039**，即原始 64 位列表的 **20.4%**，闸门 `<= 0.50` 通过。
  - rank 加速目录 512,144 字节，占编码体积 **15.70%**，闸门 `<= 0.20` 通过。
  - EF 中位吞吐约 **3,452,462 queries/s**（289.6 ns/query）。
  - 同语言显式 Python 列表二分中位约 463,080 queries/s（2,159 ns/query），加速
    **7.46×**，闸门 `>= 5.0x` 通过。
  - 同次报告中，对原始 `array('Q')` 显式二分的中位加速为 **5.29×**；对标准库
    `bisect` 列表二分的中位加速为 **2.87×**。
- 所有基准实现的查询校验和一致；任一合法成员漏查都会使验收失败。

`benchmarks/benchmark.py` 还报告 `array('Q')` 显式二分和标准库 `bisect` 对照。
性能数字随主机负载波动；脚本使用固定种子、预热、多轮中位数和硬断言，不以单次
计时作为正确性依据。

## 快速开始

```bash
# 构建 ctypes C 共享库（需要 gcc；Python 头文件不是必需）
make native

# 运行全部单元测试
python3 -m unittest discover -s tests -v

# 运行性能与资源闸门，生成 artifacts/benchmark-report.json
python3 benchmarks/benchmark.py --json artifacts/benchmark-report.json

# 运行完整验收（单元测试 + 边界场景 + 基准 + JSON 报告）
python3 acceptance.py

# 一键检查：构建、测试、基准、读取基准报告做汇总验收
bash scripts/check.sh
```

若系统安装了 Python 开发头文件，也可编译 CPython 扩展以进一步降低调用边界开销：

```bash
gcc -O3 -march=native -std=c11 -shared -fPIC \
  $(python3-config --includes) \
  elias_fano/_ef_native.c elias_fano/_ef_core.c \
  -o elias_fano/_ef_native$(python3-config --extension-suffix)
```

当前工作区已包含本环境编译好的 `elias_fano/libefano.so` 和
`elias_fano/_ef_native.cpython-312-x86_64-linux-gnu.so`；缺少扩展时会自动使用
ctypes 库，两者都不可用时使用精确的纯 Python 内核。

## API 示例

```python
from elias_fano import EliasFano, merge_adjacent

# 输入无需预先排序；构建默认排序并保留所有重复出现
postings = EliasFano.build([42, 7, 42, 10**18, 2**64 - 1])

len(postings)              # 5：重复项按出现次数计数
postings.to_list()         # [7, 42, 42, 10**18, 18446744073709551615]
iter(postings)             # 顺序遍历，重复项完整保留

42 in postings              # True，精确成员查询
postings.contains(43)      # False
postings.multiplicity(42)   # 2
postings[0]                # 7

blob = postings.to_bytes()
restored = EliasFano.from_bytes(blob)

left = EliasFano.build([1, 1, 3, 8])
right = EliasFano.build([1, 2, 3, 3, 9])
merged = merge_adjacent(left, right)
merged.to_list()
# [1, 1, 1, 2, 3, 3, 3, 8, 9]
merged.is_sorted()          # True
```

`EliasFano.build(..., low_bits=k)` 可强制低位宽度；默认在 `0..64` 中枚举并选择
使规范编码字节数最小的切分。`merge_adjacent` 也接受普通可迭代对象，内部先构建
对应表，再按两个非降序列表流式归并。

## 语义保证

- 文档号必须是 `[0, 2^64-1]` 内的整数；越界或非整数查询按“不存在”处理，构建
  输入中的非法值抛出 `ValueError`/`TypeError`。
- 重复项是多重集的一部分：顺序遍历、`multiplicity` 和相邻合并都保留全部副本，
  不会把重复输入折叠成集合。
- 空表可构建、遍历、查询、序列化和合并；空表成员查询恒为 `False`。
- 极大间隔和超长文档号使用完整 64 位范围；高位向量长度由实际最大值和元素数
  决定，低位宽度可到 64，避免把 `2^64-1` 截断或近似。
- 成员查询只使用编码中的精确位和整数比较，不使用 Bloom、哈希近似或概率结构。
  随机测试将原生内核、纯 Python 内核和排序参考列表三方比对。
- 合并采用两路归并，相等元素按左表先、右表后的顺序加入；输出仍为非降序列表，
  测试覆盖空表、重叠重复、分区拼接和多表 `merge_all`。

## 编码与查询设计

对非降序列表 `x_i`，选择低位宽度 `b`，令 `low_i = x_i mod 2^b`、
`high_i = floor(x_i / 2^b)`：

- 低位按固定 `b` 位连续打包到 `uint64` 字数组；`b=0` 时不存低位。
- 高位写入一个位向量，第 `i` 个元素对应的 1 位于 `p_i = high_i + i`。重复高位
  会形成相邻 1，因此重复次数不会丢失。
- 位向量上建有自适应采样 rank 目录；构建器在 20% 额外工作集预算内选择
  stride `1/2/4/8/16/32/64`，基准负载选择全字 rank（stride=1）。
- 查询时利用 `G(p) = p - rank(p)` 的单调性二分定位目标高位组，再在该组的
  定宽低位中二分精确值；跨 64 位字的连续 1 段由专用 run-length 逻辑处理。
- 序列化格式为 `EFAN` 头（版本、数量、最大值、低位宽度、各段长度）加低位和
  高位规范字节；rank 目录可由编码重建，不写入持久化格式。

## 目录

- `elias_fano/core.py`：构建器、EF 编码、遍历、`contains`、`multiplicity`、
  序列化、合并和纯 Python 精确内核。
- `elias_fano/_ef_core.c`：无 Python 依赖的 C 查询内核。
- `elias_fano/native.py`：ctypes 加载与缓存指针适配器。
- `elias_fano/_ef_native.c`：可选 CPython 扩展绑定和缓存 `Kernel` 类型。
- `tests/test_correctness.py`：13 个单元/属性/资源测试。
- `benchmarks/benchmark.py`：固定种子性能、压缩和内存闸门基准。
- `acceptance.py`：汇总测试、边界场景和基准，输出
  `artifacts/acceptance_report.json`。
- `scripts/check.sh`：一键验收脚本。

## 验证命令

```bash
python3 -m compileall -q elias_fano benchmarks tests acceptance.py
python3 -m unittest discover -s tests -v
python3 benchmarks/benchmark.py
python3 acceptance.py --quick
```

`--quick` 使用较小工作负载做冒烟；正式验收使用默认 2,000,000 表和 7 轮计时。
