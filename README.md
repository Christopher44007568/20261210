# ksdiff — 精确分块两样本分布差异检验

`ksdiff` 是一个零第三方 Python 依赖的两样本 Kolmogorov–Smirnov 分布差异组件。
核心路径使用 C++17 精确 LSD 基数排序和 `__int128` 有理计数比较，Python 侧提供
缺失感知、任意分块累加、顺序无关结果、纯 Python 独立参考和 CLI。没有直方图近似、
抽样、分位数截断或尾部落点跳过；重复值按同一个经验 CDF 跳变处理。

## 精确语义

对有效样本 `A`、`B`（缺失值先显式剔除，绝不按 0 参与），定义右连续经验分布：

```text
F_A(x) = count(A_i <= x) / n_A
F_B(x) = count(B_j <= x) / n_B
D      = max_x |F_A(x) - F_B(x)|
```

扫描两个有序序列的并集。每个不同坐标 `x` 一次性消费两侧所有等于 `x` 的重复值，
然后比较精确有理分数：

```text
|count_A(x) * n_B - count_B(x) * n_A| / (n_A * n_B)
```

C++ 与 Python 参考都用整数分子/分母选择最大值，不用浮点误差决定候选。多个坐标
取得相同最大值时，严格只在更大时更新，因此返回**最小坐标**（最早最大值位置）。
该规则只依赖数值排序和计数，不依赖输入块边界、块到达顺序或重复运行。

同时返回有符号分量：

- `d_plus = max(F_A - F_B)` 及其最早坐标；
- `d_minus = max(F_B - F_A)` 及其最早坐标；
- 绝对 `statistic` 与 `location` 来自两者中的全局最大者。

`p_value` 是可选的渐近 Kolmogorov 生存函数结果（带常见有限样本修正），用于报告
显著性；题目要求的 `statistic` 和 `location` 不依赖该近似。空组使用显式状态：

- 双空：`status="both_empty"`、`D=0.0`、`location=None`；
- 单侧空：`status="one_empty"`、`D=1.0`、`location=非空组最大值`；
- 全部为缺失：按对应空组处理，并在 `missing_a/missing_b` 中计数。

## 快速开始

```bash
bash build.sh                 # g++/clang++ 构建 build/libksdiff.so 并复制到包内
python3 examples/demo.py
bash run_tests.sh             # 构建 + 15 个 unittest + 内存 + 4x 性能门禁
```

Python API：

```python
from ksdiff import ks_diff, KSDiffer

result = ks_diff(
    [1.0, 1.000000000001, 2.0, None, float("nan")],
    [1.0, 2.0, 2.0, 3.0],
    p_value=True,
)
print(result.statistic, result.location)
print(result.n_a, result.n_b, result.missing_a, result.missing_b)
print(result.to_dict())

differ = KSDiffer(backend="auto")
for chunk_a, chunk_b in sharded_pairs:
    differ.add_chunk("a", chunk_a)
    differ.add_chunk("b", chunk_b)
answer = differ.result()
```

也可以直接传两组分块迭代器：

```python
from ksdiff import ks_diff_chunks

result = ks_diff_chunks(chunks_a, chunks_b, backend="native")
```

CLI 读取单列 CSV/TSV（自动跳过非数值首行，识别 `None`、`NaN`、`NA`、空字符串等）：

```bash
python3 -m ksdiff group_a.csv group_b.tsv --delimiter $'\t' --column-b 0 --json
python3 -m ksdiff a.csv b.csv --missing -999 --alpha 0.01
```

## 输入与缺失约定

- 数值类型：Python `int`（含 `bool`）、`float`、`array('q'/'d')`、列表/元组；
  紧凑快路径支持 `int64` 与 `float64`，并支持一组整数、一组浮点的精确跨类型比较。
- 超大 Python 整数、`Decimal`、`Fraction` 等进入纯 Python 精确排序回退，不截断。
- 默认缺失标记：`None`、`float('nan')`、空字符串、`NaN/NA/N/A/null/none/.` 等；
  可用 `missing_values=[...]` 或 CLI `--missing` 增加哨兵。
- 缺失值计入 `missing_a/missing_b` 和 `raw_count_*`，但不进入有效样本数、分母或排序。
- `-0.0` 与 `+0.0` 数值相等；结果坐标规范化为 `0.0`，不会因符号位产生不同答案。
- 输入列表/数组不会被修改；原生内核只排序组件自己的紧凑缓冲或批量转换副本。

## 性能与内存

环境为 Ubuntu 24.04、Python 3.12.3、g++ 13.3、AMD Ryzen 7 9700X（16 逻辑核）。
性能基线是对同样的两个 Python `list[float]` 执行普通内置 `sorted(a); sorted(b)`；
组件时间包含批量转换、缺失压缩、C++ 排序、精确扫掠和结果构造（关闭 p-value）。

| 每组合有效样本 | 合计样本 | 普通全量排序中位 | `ksdiff` 端到端中位 | 加速比 |
|---:|---:|---:|---:|---:|
| 1,000,000 | 2,000,000 | 0.2692 s | 0.0499 s | **5.40×** |
| 5,000,000 | 10,000,000 | 1.8078 s | 0.3696 s | **4.89×** |
| 10,000,000 | 20,000,000 | 4.0505 s | 0.7319 s | **5.53×** |

默认 `bench/benchmark.py --strict` 使用 100 万/组、9 次重复，任一中位加速低于 4.0
或原生/Python 对拍不一致即失败。报告写入 `artifacts/benchmark-report.json`；
500 万和 1000 万规模报告分别在 `artifacts/benchmark-report-5m.json`、
`artifacts/benchmark-report-10m.json`。

内存方面，热路径使用 `array('d'/'q')` 的紧凑 8 字节值，不保存 Python float 对象。
均衡两组时，LSD 基数排序只在排序当前组时申请一个同长度临时数组；
逻辑峰值记录槽位为 `(n_a+n_b)+max(n_a,n_b)=1.5(n_a+n_b)`。倾斜组大小下，
超过合计一半的组自动改用原地 `std::sort`，临时槽位仍不超过较小组。
`bench/memory_check.py` 按分块喂入并输出紧凑载荷、逻辑峰值和 RSS：

```bash
python3 bench/memory_check.py --strict --n-each 2000000
KSDIFF_FULL=1 ./run_tests.sh   # 额外跑 1000 万/组内存和 500 万/组性能
```

1000 万/组、合计 2000 万 `float64` 的分块核查中，紧凑载荷为 152.6 MiB，
进程峰值 RSS 约 250 MiB（含 Python 运行时、分配器和已释放高水位）；
组件算法的紧凑记录槽位比为严格 `1.500`。若运行环境对 RSS 口径有更严格限制，
可进一步接入临时外存排序；当前实现没有用外存或近似换内存。

## 正确性验证

- `tests/test_ksdiff.py`：15 个 unittest，包含独立暴力 oracle、120 组随机/重复/
  缺失 fuzz、手工并列坐标、`int64/float64` 边界、空组、哨兵缺失、CLI CSV、
  分片正反序/随机置换/空块/重复运行、原生与 Python 后端逐值对拍。
- `ksdiff/reference.py`：与 C++ 无共享排序/扫描代码的 Python 精确参考，使用
  `sorted` 和整数有理计数；`backend="python"` 可在无编译器时运行。
- C++ ABI 同时提供 `f64`、`i64`、跨类型 mixed 和 NaN 压缩入口；ctypes 声明与
  C 结构体逐字段对应，ABI 版本不匹配会报错。

一键命令：

```bash
bash run_tests.sh
python3 -m unittest discover -s tests -v
python3 bench/benchmark.py --strict
python3 bench/memory_check.py --strict
```

## 目录结构

```text
ksdiff/
  api.py          # ks_diff / ks_diff_chunks / KSDiffer 公开 API
  engine.py       # 后端选择、结果构造、p-value 接线
  normalize.py    # 缺失策略、批量紧凑转换、分块累加器
  native.py       # ctypes ABI、结构体、库加载与 NaN 压缩
  reference.py    # 独立 Python 精确 KS 参考
  stats.py        # 渐近 KS p-value
  types.py        # KSDiffResult
  cli.py          # CSV/TSV 命令行
src/ks_diff.cpp   # C++17 精确基数排序、跨类型比较、有理 KS 扫掠
tests/            # unittest 契约与对拍
bench/            # 4x 性能门禁和内存核查
examples/demo.py  # 可运行示例
build.sh          # 构建并复制 libksdiff.so
run_tests.sh      # 构建、测试、内存、性能一键验证
```

## 环境要求

- Python 3.10+，仅标准库；pytest 可选。
- 重建原生库需要 `g++` 或 `clang++`（支持 C++17/GNU 扩展）。
- 仓库已包含当前 x86_64 Ubuntu 环境构建的 `ksdiff/native/libksdiff.so`；
  若二进制不可用，包会自动使用等价纯 Python 精确引擎，但性能门禁应在构建后运行。
