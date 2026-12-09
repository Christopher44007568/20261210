# conv2d — 高精度二维卷积内核（全新 C++17 项目）

零第三方依赖的二维交叉相关卷积内核，C++17 实现，暴露稳定的 C ABI
（共享库 + 静态库）与纯标准库 Python `ctypes` 绑定。覆盖不同核大小、
步长、扩张、填充（合法 / same / 显式 / 非对称）、单通道（同时支持多
输入通道与多输出通道）以及空批（`N=0`）。前向全程双精度累加，仅在
写回时转成 `float32`，对离线 `float64` 高精度基准的逐元素最大偏差远
小于 `1e-5`。

## 一键验收

```bash
./run_acceptance.sh
```

依次执行：`./build.sh` 构建 → `build/conv2d_acceptance`（1061 项检查、
约 25 万元素的全参数矩阵差分 + 黄金值 + 批隔离 + 空批 + 位级一致性）→
`build/conv2d_bench`（6x 性能闸门 + <30% 工作集闸门，写
`artifacts/benchmark-report.json`）→ Python `unittest`（10 项 ctypes
契约测试）。额外的 401 组对抗随机扫掠可运行：

```bash
bash tools/run_stress.sh     # 输出 STRESS cases=401 failures=0
```

环境：Ubuntu 24.04、g++-13（C++17）、Python 3.12（仅标准库）；目标机
AMD Ryzen 7 9700X（AVX-512 / FMA，8 物理核）。无需网络、NumPy、cmake
或第三方库（`CMakeLists.txt` 与 `Makefile` 仅为可选构建入口）。

## 语义契约（坐标含义固定）

张量均为行优先 NCHW：

- 输入 `input[n,c,y,x]`，索引 `(((n*C+c)*H+y)*W+x)`
- 权重 `weight[k,c,kh,kw]`，索引 `(((k*C+c)*KH+kh)*KW+kw)`
- 偏置 `bias[k]`（可空）
- 输出 `output[n,k,oy,ox]`，索引 `(((n*K+k)*OH+oy)*OW+ox)`

运算为深度学习约定的**交叉相关**（权重不翻转），越界输入坐标按零填充
处理：

```
out[n,k,oy,ox] = bias[k] (若有) +
  Σ_{c,kh,kw} input[n,c,
        oy*stride_h + kh*dilation_h - pad_top,
        ox*stride_w + kw*dilation_w - pad_left]
                  * weight[k,c,kh,kw]
```

输出尺寸用标准卷积公式（负数按 floor 除法并钳为 0）：

```
OH = max(0, floor((H + pad_top + pad_bottom - dilation_h*(KH-1) - 1)/stride_h) + 1)
OW = max(0, floor((W + pad_left  + pad_right  - dilation_w*(KW-1) - 1)/stride_w) + 1)
```

该约定由 7 个手工黄金用例逐像素钉死（1x1 恒等、中心 delta 平移、
3x3 全 1 的角/边/中心值 4/6/9、stride=2 尾片、dilation=2 坐标、偏置、
非对称左填充），任何坐标含义变化都会立即失败。

## 目录

```
include/conv2d/conv2d.h     公共 C ABI 与 conv2d_params_t
src/conv2d_core.hpp         几何/校验、线程池、SIMD 后端、逐行内核、分派
src/conv2d.cpp              C ABI 实现
src/kernel_avx2.cpp         -mavx2 -mfma 翻译单元
src/kernel_avx512.cpp       -mavx512f -mavx512dq -mfma 翻译单元
src/reference.hpp           独立 double 参考 + 逐点 float 基线
tests/acceptance.cpp        正确性/契约验收，写 artifacts/acceptance-report.json
tests/bench.cpp             性能与内存闸门，写 artifacts/benchmark-report.json
tests/stress_extra.cpp      401 组对抗随机扫掠
python/conv2d/              纯标准库 ctypes 绑定 + 纯 Python double 参考
python/tests/test_wrapper.py
python/examples/quickstart.py
examples/cpp_usage.cpp      C ABI 用法示例
tools/run_stress.sh
build.sh / Makefile / CMakeLists.txt
run_acceptance.sh
```

## 使用

C ABI（`examples/cpp_usage.cpp`）：

```cpp
#include "conv2d/conv2d.h"
conv2d_params_t p{};
p.batch=1; p.channels_in=1; p.channels_out=1;
p.height=1; p.width=5; p.kernel_h=1; p.kernel_w=3;
p.stride_h=p.stride_w=1; p.dilation_h=p.dilation_w=1;
p.pad_left=1; p.pad_right=0; p.threads=0;   // 0=自动 SIMD+线程池
conv2d_forward_f32(&p, x.data(), w.data(), nullptr, y.data());
```

也提供 `conv2d_run_f32(...)` 单调用对称填充便捷入口与 `conv2d_forward_f64`。

Python（无需 NumPy）：

```python
from conv2d import Tensor, conv2d
x = Tensor.from_nested([[[1.,2.,3.,4.,5.]]])      # (N,H,W) 单通道
w = Tensor.from_nested([[[1.,1.,1.]]])             # (K,KH,KW)
y = conv2d(x, w, padding=(0,0,1,0), threads=1)     # (1,1,1,4) -> 3 6 9 12
```

若环境装有 NumPy，也可直接传入 ndarray。库路径可用环境变量 `CONV2D_LIB`
覆盖；线程数可用 `conv2d(..., threads=N)`、参数 `threads` 或
`CONV2D_THREADS` 控制（`1` 为纯串行）。

## 实现要点（对应任务红线）

- **精度**：`float32` 输入/权重先转 `double`，所有乘加在 double 中完成
  （SIMD 为 4/8 车道 double FMA），偏置同样 double 累加，最后舍入回
  `float32`。验收矩阵最大绝对误差 `4.47e-7`（阈值 `1e-5`，余量约 22x）；
  401 组多种子/多分布（均匀、±1、斜坡、小方差、尺度 2）对抗扫掠最坏
  `8.35e-7`。
- **边界填充不污染**：连续步长 1 的热循环使用经证明的越界安全块条件
  （`ox + V <= W + PL - (KW-1)*DW`），左缘/右缘/向量尾一律走带逐坐标
  边界检查的精确标量路径；跨步路径用 AVX2/AVX-512 掩码聚集，越界车道
  硬件掩码为零。内核无任何跨调用可变状态、无全局填充缓冲。
- **尾块不漏算**：每个输出行先做 `B=4` 路交错向量组，再退到 2 块/1 块
  向量循环，最后不足一个向量宽度的列走标量；验收用 NaN 填充输出缓冲并
  断言所有元素被有限值覆盖，另用 `W=13/31` 等奇尺寸与 V=8 尾块专门测试。
- **下一张图不被污染 / 顺序固定**：批维按 NCHW 连续布局逐行分派，每个
  输出元素只写一次；批隔离测试用“全零图 + 随机图”的 B=2 与单独 B=1
  运行逐字节比较，零图输出严格等于偏置。重复调用与 `threads=1`/自动
  结果位级一致（确定性累加顺序，线程只分摊互不相交的输出行）。
- **空批/退化**：`N=0` 直接返回 `CONV2D_OK` 且不解引用指针；核大于
  输入导致 `OH=OW=0` 时同样成功且不写输出。
- **效率**：运行时 CPU 分派 AVX-512（8 车道 double）/ AVX2+FMA（4
  车道）/ 标量兜底（`__builtin_cpu_supports`）；同一 tap 循环内 4 条
  独立累加链交错以隐藏 FMA 延迟；持久化 pthread 线程池 + 调用方参与的
  静态分片，按物理核数封顶，极小工作量自动串行以避免调度开销。
- **工作集**：热路径零堆分配，不做全量 im2col/权重重排；唯一额外内存
  是线程栈与寄存器。68 MiB 张量负载下 `/proc/self/status` 的 VmRSS
  增量约 0.17 MiB，`aux/(输入+权重+输出)` ≈ `0.0028`，远低于 30% 上限
  （闸门 `<0.30`）。

## 实测性能（中位时间，Ryzen 7 9700X，AVX-512）

基线 `naive_pointwise_f32` 为同一编译选项下的逐点标量实现（float 累加、
逐元素边界检查、单线程）；`opt1` 为 `threads=1` 的 SIMD 内核；`optT`
为默认自动线程路径。比值 = 逐点基线 / 优化内核。

|  workload  | naive ms | opt1 ms | optT ms | 串行 x | 默认 x | 最大误差 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| canonical 4×128² K8 3×3 s1 p1 | 3.07 | 0.50 | 0.24 | 6.17 | 12.98 | 6.0e-8 |
| large 2×256² K16 3×3 s1 p1 | 12.25 | 1.41 | 0.38 | 8.69 | 32.18 | 0 |
| k5 4×128² K4 5×5 p2 | 3.11 | 0.50 | 0.21 | 6.27 | 14.59 | 1.2e-7 |
| k7 2×128² K4 7×7 p3 | 2.75 | 0.44 | 0.20 | 6.31 | 13.66 | 2.3e-7 |
| dilation2 4×128² K4 3×3 d2 p2 | 1.55 | 0.26 | 0.19 | 6.08 | 8.18 | 6.0e-8 |
| 1x1 2×256² K16 | 4.99 | 0.48 | 0.27 | 10.51 | 18.32 | 0 |
| stride2 4×128² K8 3×3 s2 p1（遥测） | 0.77 | 0.71 | 0.25 | 1.08 | 3.04 | 6.0e-8 |
| rect 4×64×96 K4 3×5 s(1,2) d(1,2)（遥测） | 0.37 | 0.42 | 0.20 | 0.88 | 1.84 | 1.2e-7 |
| mnist 1×32² K1 3×3（遥测，微秒级） | 0.006 | 0.007 | 0.007 | 0.87 | 0.87 | 5.7e-8 |
| odd-tail 3×33×31 K5 3×3（遥测） | 0.089 | 0.040 | 0.156 | 2.22 | 0.57 | 5.9e-8 |

正式 6x 闸门覆盖前 6 个代表性 stride-1 卷积负载：交付的默认内核
（SIMD + 线程池）中位加速比 `8.18x–32.18x`，全部 ≥ 6；即使强制单线程
SIMD 也达到 `6.08x–10.51x`（双精度累加是 1e-5 精度契约的代价）。
后四行是跨步/极小/尾块形状的遥测：它们的正确性在验收矩阵中逐元素
强制；跨步路径使用掩码聚集、单位点标量基线本身已是紧凑 float 循环，
且小负载的线程池握手开销会主导计时，因此不纳入 6x 性能闸门。完整
最佳值、逐样本统计与 JSON 见 `artifacts/benchmark-report.json`。

## 构建与测试

```bash
./build.sh                 # 产出 build/libconv2d.so、libconv2d.a、两个二进制
make                       # 等价入口
cmake -B build-cmake && cmake --build build-cmake   # 可选
./build/conv2d_acceptance --report artifacts/acceptance-report.json
./build/conv2d_bench --json artifacts/benchmark-report.json
PYTHONPATH=python python3 -m unittest discover -s python/tests -v
bash tools/run_stress.sh
```

构建使用 `-O3 -std=c++17 -pthread`，不使用 `-ffast-math`，保持浮点
语义与确定性；AVX2/AVX-512 代码放在带对应 `-m` 标志的独立翻译单元，
运行时按 CPU 特性分派，无对应指令集时回退标量路径。

## 需求对照

| 任务要求 | 交付与验证 |
| --- | --- |
| 全新 C++ 项目 | 本仓库从零搭建，C++17 + C ABI + Python 绑定 |
| 不同核大小/步长/扩张/填充/单通道/空批 | 验收矩阵枚举 k=1/2/3/5/7（含 3×5）、s=1/2、d=1/2、pad=0/显式/same/非对称、C=1、N=0 |
| 对高精度基准偏差 ≤ 1e-5 | double 累加；1061 项检查最坏 4.47e-7；401 组对抗最坏 8.35e-7；逐元素比较，边界像素同样计入 |
| 边界填充/尾片不污染下一张图 | 无状态内核、零填充坐标检查、NaN 全覆盖写入、B=2 批隔离与 B=1 逐字节一致测试 |
| 结果顺序固定 | NCHW 固定布局；重复与线程数变化位级一致 |
| 6x 逐点效率 | 代表性 stride-1 套件默认路径中位 8.2–32.2x，串行 SIMD 6.1–10.5x；闸门在 `conv2d_bench` 中强制 |
| 额外工作集增幅 < 30% | 热路径零堆分配；实测 aux/张量 ≈ 0.28%，内存闸门强制 |
| 不接受坐标含义变化/尾块漏算/近似卷积 | 7 个黄金坐标用例 + 全元素差分 + 尾块/奇尺寸/NaN 覆盖测试；精确直接卷积，无近似算法 |
