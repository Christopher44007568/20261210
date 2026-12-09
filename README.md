# editbatch — C++ 批量编辑距离评分组件（Python 调用）

空工程交付的批量编辑距离评分库：核心是 C++17 字节级 Levenshtein 动态规划，
通过稳定的 C ABI 与 ctypes 暴露给 Python，零第三方运行时依赖（不需要
pybind11、NumPy 或 Python 头文件）。每次调用返回每个样本的
`(score, end)`，对空串、长公共前缀、任意二进制字节、并列最优端点和超长
长度差都给出确定结果，并与仓库内独立的朴素 Python 参考实现逐项一致。

## 语义与并列规则（验收口径）

所有代价均为单位代价：匹配 0、替换 1、插入 1、删除 1（标准 Levenshtein，
不含相邻换位 Damerau 扩展）。输入按字节处理；Python 的 `str` 按 UTF-8
编码为字节，`bytes`/`bytearray`/`memoryview` 逐字节原样使用，因此
`NUL`、`0x80..0xFF` 等二进制数据不会被 C 字符串截断或转义。

主接口 `batch_score(pairs)` 的语义是**端前缀最优对齐**：对每对
`(query, target)`（记 `A`、`B`），

```
score = min_{0 <= k <= |B|} Lev(A, B[0:k])
end   = min { k : Lev(A, B[0:k]) == score }
```

即整个查询 `A` 都参与对齐，目标 `B` 只取一个前缀 `B[0:k]` 与之做编辑
距离，`B[k:]` 作为自由后缀不计代价；`end` 是该前缀在 `B` 中的**排他结束
偏移**（数值上等于最后一个被消费字节的 1-based 位置），范围
`0..|B|`。并列时按 `k` 升序扫描、仅在严格更小时更新，因此**最早端点
获胜**，结果与 Python `min`/`numpy.argmin` 取首个最小值的惯例一致。
该规则对重复调用、批次顺序和线程数都保持稳定。

边界行为（测试中逐项钉死）：

- `A` 为空：`score=0, end=0`（任意 `B`）。
- `B` 为空：`score=|A|, end=0`。
- `A == B`：`score=0, end=|B|`。
- 典型并列：`(b"a", b"ba")` 的端点 `k=0,1,2` 代价都为 1，返回
  `(1, 0)`（最早）；`(b"\x00\x00\x00", b"\x00\x00\x01")` 返回
  `(1, 2)`（匹配两个 NUL 后删除第三个查询字节，早于替换到端点 3）。

另外提供两个同引擎、同确定性规则的入口，覆盖常见的其他“分数+结束位置”
口径：

- `batch_levenshtein(pairs)` / `levenshtein(a, b)`：完整标准编辑距离，
  返回整数距离（此时结束位置恒为 `|B|`，由结果长度体现）。
- `batch_substring_score(pairs)`：**子串窗口**对齐，目标两端都自由
  （DP 首行初始化为 0），返回最优窗口的 `(score, end)`，并列取最早列。
  例如 `(b"z"*6, b"a"*300000 + b"z"*6 + b"a"*300000)` 返回
  `(0, 300006)`，即深埋的精确匹配结束位置。

## 快速开始

```bash
bash build.sh          # 用 g++/clang++ 编译 build/libeditbatch.so
python3 examples/demo.py
python3 -m editbatch selftest
```

Python 调用：

```python
from editbatch import batch_score, score_pair, batch_levenshtein, levenshtein

results = batch_score([
    (b"abc", b"abc"),          # ScoreResult(score=0, end=3)
    (b"a", b"ba"),             # ScoreResult(score=1, end=0)  (并列取最早)
    ("café", "café"),          # str 按 UTF-8 -> score=0, end=5 (é 占 2 字节)
])
score, end = score_pair(b"kitten", b"sitting")  # 前缀口径 (2, 6)
d = levenshtein(b"kitten", b"sitting")         # 完整 Levenshtein = 3
```

`ScoreResult` 是 `(score, end)` 的 NamedTuple，支持解包、属性访问和
`_asdict()`。批次也可用两个等长序列：`batch_score_vectors(queries, targets)`。
需要并行分片时传 `threads=N`（默认 `1` 串行；输出顺序与输入一致）。
若尚未编译，首次 `import editbatch` 会自动调用 `build.sh` 兜底构建。

## 验证

一键全量验证（构建 + 37 个 unittest + 内存核查 + 15 倍性能门禁）：

```bash
bash run_tests.sh
```

也可以分步运行：

```bash
python3 -m unittest discover -s tests -v   # 零依赖，标准库 unittest
python3 -m pytest tests/ -q               # 装有 pytest 时同样可收集
python3 bench/memory_check.py
python3 bench/benchmark.py --strict        # 15x 门禁；--full 跑更重负载
```

正确性策略：`editbatch/reference.py` 是与 C++ 无共享代码的朴素全矩阵
Python 参考；`tests/test_parity.py` 对三种语义做逐项对拍，包括
二进制字母表 `{0,1}` 长度 0..6 的全部 16,129 对、三字母表长度 0..4 的
全部 14,641 对，以及约 2,740 组随机/中等长度对（覆盖两种滚动方向与
剪枝分支）。`tests/test_edge_cases.py` 钉死题目点名的五类边界和并列
规则；`tests/test_batch_and_api.py` 覆盖批次顺序、空批、多线程一致、
重复调用无状态泄漏、输入不被修改和 API 形态。

## 性能与内存（本机实测）

环境：Ubuntu 24.04、g++ 13.3.0（`-O3 -std=c++17 -fPIC`，
`-Wall -Wextra -Wshadow -Wconversion -Werror -Wpedantic` 干净通过）、
Python 3.12.3、16 核。基线是同一 `(score, end)` 语义的朴素纯 Python
滚动 DP（约 9 百万单元格/秒），C++ 为串行单线程（约 790 百万单元格/秒）：

| 负载 | 对数 | 单元格数 | 朴素 Python | C++/ctypes | 加速比 |
|---|---:|---:|---:|---:|---:|
| balanced-random（500–1000，字母表 4） | 24 | 13.26M | 1.41 s | 0.017 s | **83.9×** |
| balanced-large（800–1600） | 16 | 24.10M | 2.71 s | 0.030 s | **89.0×** |
| levenshtein-full | 12 | — | 0.54 s | 0.007 s | **81.6×** |
| balanced-random，`threads=4` | 24 | 13.26M | 1.40 s | 0.005 s | 276× |
| length-gap-binary（查询 4–32，目标 2万–10万） | 12 | 14.54M | 1.40 s | <0.001 s | 数十万×（精确剪枝） |
| long-common-prefix（800 公共前缀+尾变异） | 8 | 10.94M | 1.11 s | 0.001 s | 831×（前缀锚定） |

最公平的全 DP 均衡负载也有 84× 以上，相对 15× 门禁有 5 倍以上余量；
`bench/benchmark.py --strict` 会在任一负载低于 15× 时以非零码退出。

内存：每个样本只保留**一条**长度 `min(|A|,|B|)+1` 的 `int32` 滚动行
（就地更新 + 一个对角标量），算法工作集为 `O(min(n,m))` 个单元格，
不使用 `O(nm)` 全矩阵、不在 C++ 内拷贝输入、不缓存历史批次；
`bench/memory_check.py` 实测处理 200 万字节单边输入时进程峰值 RSS
约 18 MiB（其中 Python 运行时基线约 10 MiB）。批次的指针/长度数组与
输出数组为 `O(批大小)`，属于调用接口本身的开销。

## 加速手段与正确性边界

- 公共前缀精确锚定：剥离最长公共前缀后求解，结束坐标加回前缀长度；
  该变换对 Levenshtein 和端点最小问题严格等价，专门保证长公共前缀下
  `end` 坐标不错位。
- 长度差下界精确提前终止：端点 `k` 满足 `d(k) >= |n-k|`；扫描中一旦
  该下界超过当前最优分，后续端点在数学上不可能更优或打平，立即停止。
  剪枝不改变分数与最早端点规则。
- 方向自适应：滚动行落在较短串一侧，保证内存随较短输入线性；内层循环
  连续内存、字节比较、分支最小化，`-O3` 向量化友好。
- 批次可选 `std::thread` 分片：每对样本使用独立局部缓冲，输出写入
  各自槽位；C++ 侧没有任何可变全局状态，Python 侧只持有不可变的
  CDLL 句柄，重复/并发调用不会串状态。
- 没有启发式近似、没有阈值截断、没有跳过并列规则；所有快速路径都是
  精确等价变换。短字符串边界由穷举对拍和手工钉死用例覆盖。

## 目录结构

```
src/edit_batch.cpp        C++17 核心与 extern "C" ABI（eb_batch_score / eb_version）
editbatch/
  _native.py              ctypes 加载、ABI 声明、字节归一化与调用
  reference.py            独立朴素 Python 参考（全矩阵/滚动 oracle）
  api.py                  公开 API：batch_score / ScoreResult / levenshtein ...
  __init__.py             包入口与别名
  __main__.py             python -m editbatch selftest|version
tests/                    37 个 unittest（穷举对拍、五类边界、批次/API 契约）
bench/benchmark.py        朴素 Python 基线对比与 15x 门禁
bench/memory_check.py     工作集/峰值 RSS 核查
examples/demo.py          五类场景可运行演示
build.sh                  编译 build/libeditbatch.so
run_tests.sh              构建 + 测试 + 内存 + 性能一键验证
pyproject.toml            包元数据（无运行时依赖）
```

## 环境要求

- Linux/macOS 上的 g++（支持 C++17）或 clang++；已在 Ubuntu 24.04 +
  g++ 13.3.0 验证。
- Python 3.10+（仅标准库；ctypes 为标准库）。可选 pytest 运行测试。
