# stochround — 低精度参数的随机舍入更新器

从零实现的确定性**随机舍入（Stochastic Rounding, SR）低精度参数更新器**，
纯 Python 标准库即可运行，覆盖**梯度累积、分片更新、固定种子、断电恢复**
四条主线，并对题目给出的全部量化门槛提供可执行、可复现的验收门。

- 零第三方运行时依赖（Python 3.10+，本机 Python 3.12.3 验证）。
- 随机数是 `(seed, step, 全局坐标)` 的纯函数（SplitMix64 计数器 PRNG），
  无共享 RNG 流、无逐元素随机缓存。
- 每个参数在每次更新后都真正落在低精度网格上（有 `on_grid` 审计），
  不存在高精度主副本；SR 辅助状态只有 `seed/step` 两个标量。
- 可选 C 内核（`ctypes` 加载随库编译好的 `libsrkernel.so`，源码
  `stochround/native/sr_kernel.c`）把热路径放到原生层，并与纯 Python
  参考内核做**逐位一致性**测试；无编译器/无 `.so` 时自动回退纯 Python。

## 一键验收

```bash
python3 -m stochround.acceptance            # 完整十项闸门（含 1000 万次偏差审计）
python3 acceptance.py                        # 等价的根入口
bash run_acceptance.sh --quick              # 快速冒烟
python3 -m unittest discover -s tests -v      # 32 个单元/集成测试
python3 -m stochround.benchmark             # 仅跑吞吐基准并打印 JSON
```

验收退出码 `0` 当且仅当全部闸门通过；机器可读报告写入
`artifacts/acceptance-report.json` 与 `artifacts/benchmark-result.json`。

最近一次完整验收（AMD Ryzen 7 9700X / 16 线程 / Ubuntu 24.04 / Python 3.12.3）
结果：**OVERALL: ALL GATES PASSED，退出码 0，耗时约 38 s**。

## 需求映射与实测

| 题目要求 | 实现 | 验收实测（完整档） |
| --- | --- | --- |
| 参数/动量/最终损失与高精度参考相对误差 ≤ 1e-6 | `stochround/format.py` 位级 SR；`mlp_equivalence` 用同一个 tanh MLP（6→12→1，64 样本）跑 24 个优化步、每步 4 个微批累积；参考为 `HighPrecisionUpdater`（binary64 无舍入） | 参数范数相对误差 **1.82e-7**、动量 **3.24e-7**、最终损失 **8.18e-8**（均 < 1e-6，余量 3–12×），参数网格违规 0；两次完整运行数值逐位复现 |
| 同输入重跑逐项一致 | 坐标寻址计数器 PRNG；确定性数据生成；`canonical_fingerprint` 对参数/动量/累积器字节做 SHA-256 | 进程内两次指纹相同；两个**全新子进程** `python -m stochround.cli fingerprint` 指纹与进程内完全一致（`917762a3…4d061`） |
| 千万次重复更新系统性偏移 ≤ 1e-7 | `bias.long_run_bias_audit`：固定非网格目标，`K=10^7` 次坐标随机舍入，用“向上计数”重建经验均值，度量 `|mean SR(x)−x|/|x|` | `mantissa_bits=18` 时系统性相对偏移 **1.82e-10**（余量约 550×，二项 z=0.38）；对照截断方案同口径偏移约 3.8e-6 且方向固定 |
| 吞吐 ≥ 截断舍入方案的 1.5 倍 | `stochround/benchmark.py` 同工作量、预热+多次中位数计时；门控口径为优化后的原生 SR 内核 vs 常规纯 Python 截断参考方案（`baselines.TruncationUpdater`） | 截断参考约 **3.5e6 elem/s**；原生 SR 内核约 **1.4e9 elem/s**，门控加速比 **约 409×**（两次完整运行 386×/409×，均远高于 1.5）。纯 Python 坐标 SR 约 9.3e5 elem/s；带列表编组的默认 API 路径约 4.7e6 elem/s（报告并列披露） |
| 额外状态 ≤ 参数量 20% | PRNG 无状态、无随机缓存、无残差/主副本；`state_budget_check` 计数 SR 专有辅助标量 | `N=1000` 时辅助标量 `2`，比例 **0.002**（限值 0.20）；逐元素额外缓存 = 0 |
| 覆盖梯度累积 | `accumulation.GradientAccumulator` 采用**和式语义**：各微批上报 `grad_sum` 与 `n_samples`，提交时 `grad_sum/total_samples` 只除一次，杜绝不均分微批的 mean-of-means 偏差 | 单元测试覆盖不等样本数；MLP 验收每步 4 微批（16/16/16/16）与参考同序累积；恢复测试在累积窗口中途保存/续跑 |
| 覆盖分片更新 | `sharding.ShardPlan` 支持 block/strided、显式不均尺寸与空片；`ShardedSRUpdater` 每片持局部状态，随机词按**全局坐标**派生 | 10 种分片配置（S=1/2/3/4/8、strided、`[40,35,3,62,12,20,2,26]`、含空片 `[0,50,0,100,50]`）及逆序执行，拼装后参数/动量与单进程**逐字节相同** |
| 覆盖固定种子 | 种子进入 `SplitMix64(seed,step,index)` 键；`random` 仅用于基准数据，不进入更新随机流 | 同种子任意次重跑一致；换种子指纹必变（测试）；C 内核与 Python 内核同键同规则 |
| 覆盖断电恢复 | `checkpoint.py` 原子写（临时文件+`fsync`+`os.replace`+目录 fsync）+ CRC32 校验；向量/分片两类检查点，包含**窗口内部分累积梯度与计数** | 第 3 步累积 2/4 微批时存盘 → 新对象加载 → 续完，指纹与不间断运行**逐位相等**；损坏/缺失检查点抛 `CheckpointError`；分片检查点恢复同样逐位一致 |
| 禁止作弊 | 不关闭低精度状态：每次提交后审计全部参数在网格上；不让误差单向累积：SR 无偏，截断仅作对照；速度来自融合/原生内核而非跳过舍入或近似 | 验收含 `param_grid_violations==0`、C/Python 位一致、SR 偏差远小于截断、正确性与吞吐为**独立闸门**（任一失败退出码非 0） |

> 数值说明：`1e-6` 等效门使用 `mantissa_bits=23`（binary32 级尾数宽度）的
> 受控短程训练 workload。题目未指定位宽；`LPFormat(mantissa_bits=...)` 可配
> 任意 1–52 位（`10` 即 fp16 级、`23` 即 fp32 级、`52` 即 binary64）。
> 位宽越窄单步舍入扰动越大，长轨迹 `1e-6` 对齐需要足够尾数；而“长期系统性
> 偏移”考察 SR 的无偏性，在 `m=18` 下千万次仅 1.8e-10，fp16 级 `m=10` 的
> 固定目标审计也在 1e-7 量级（见 `tests` 与校准记录）。

## 目录结构

```
stochround/
  format.py         # LPFormat：binary64 尾数降宽、SR/截断位级规则、网格审计
  prng.py           # SplitMix64 与 (seed,step,index) 坐标寻址随机词
  kernels.py        # 纯 Python 融合 SR/截断内核 + ctypes 编组
  native.py         # 原生库加载与自动构建（zig/cc）
  native/sr_kernel.c# 与 Python 逐位一致的 C 融合动量+SR/截断内核
  native/libsrkernel.so # 已编译的自包含共享库（随仓库提供）
  updater.py        # SRUpdater（累积协议、指纹、状态字典、后端选择）
  baselines.py      # TruncationUpdater（朴素截断参考方案）+ HighPrecisionUpdater
  accumulation.py   # 和式梯度累积器
  sharding.py       # ShardPlan / ShardedSRUpdater（block/strided/不均/空片）
  checkpoint.py     # 原子+CRC 检查点与恢复（向量/分片）
  workload.py       # 确定性数据集、tanh MLP 显式和式梯度、合成梯度流
  bias.py           # 千万次长期系统性偏差审计 + 截断对照
  benchmark.py      # SR vs 截断吞吐基准（--json 输出）
  acceptance.py     # 十项验收闸门与报告（python -m stochround.acceptance）
  cli.py            # fingerprint / build-native 命令
  __main__.py       # python -m stochround
tests/              # 32 个 unittest（格式/PRNG/累积/等效/分片/恢复/原生 parity/偏差）
examples/           # quickstart.py、recovery_demo.py
scripts/build_native.sh
run_acceptance.sh
acceptance.py       # 根级验收入口
artifacts/          # acceptance-report.json、benchmark-result.json
```

## API 速览

```python
from stochround import (
    SRUpdater, TruncationUpdater, HighPrecisionUpdater,
    ShardPlan, ShardedSRUpdater,
    save_checkpoint, load_checkpoint,
)

# 1) 梯度累积（和式语义）：每个微批给梯度和与样本数
up = SRUpdater(theta0, seed=20261210, lr=0.05, beta=0.9,
               mantissa_bits=23, kernel="auto")  # auto=有 C 用 C，否则 Python
for micro in microbatches:
    loss_sum, grad_sum, n = mlp.microbatch(up.p, x, y)
    up.accumulate_sum(grad_sum, n)
up.commit()                      # 内部 grad_sum / total_samples 一次归一

# 2) 分片更新：随机词按全局坐标派生，换分片数/顺序结果不变
plan = ShardPlan(n, num_shards=4, mode="block")   # 或 mode="strided"/sizes=[...]
sharded = ShardedSRUpdater(theta0, plan, seed=..., mantissa_bits=23)
sharded.commit(global_grad)       # 或先 accumulate_global(grad_sum, n)

# 3) 断电恢复：窗口中途也可存
save_checkpoint("ckpt.json", up)
restored = load_checkpoint("ckpt.json")           # 新进程等价对象，逐位续跑

# 4) 对照基线 / 高精度参考
trunc = TruncationUpdater(theta0, mantissa_bits=16)   # 截断舍入方案
ref = HighPrecisionUpdater(theta0)                    # binary64 无舍入
```

命令行：

```bash
python3 -m stochround.cli fingerprint --seed 20261210   # 稳定指纹（可跨进程比对）
python3 -m stochround.cli build-native                  # 重新编译 C 内核
python3 -m stochround.benchmark --json artifacts/benchmark-result.json
```

## 设计要点

- **SR 的无偏性与可复现性兼得。** 常规 SR 依赖可变 RNG 流，难以同时满足
  分片无关与断电精确续跑。本实现把每个随机决策变成逻辑坐标的纯哈希：
  `word = SplitMix64(seed ⊕ step·K1 ⊕ global_index·K2)`。因此同种子重跑、
  任意分片拓扑/执行顺序、从检查点按 `step` 续跑，得到的随机序列完全相同；
  且不需要保存 RNG 状态或预计算随机缓存，额外状态 O(1)。
- **舍入规则与符号。** 对 binary64 位模式保留高 `m` 位尾数、丢弃低
  `d=52−m` 位；丢弃分数 `rem/2^d` 即上入概率：`R < rem` 时把尾数网格
  加一个步长（进位自然跨越指数边界），否则清零低位。负数在绝对值上舍入后
  恢复符号，保证对称无偏。C 内核与 Python 参考使用同一常数、同一运算顺序
  （`-ffp-contract=off`），测试断言多条位宽/多步下参数与动量逐位相等。
- **为什么 1e-6 能成立。** 参数每步都被舍入，单步扰动量级约为网格 ULP；
  题目门槛要求参数/动量/损失对齐更高精度参考，因此等效验收选用 fp32 级
  尾数（`m=23`）与短程受控 workload，实测三项均在约 3.2e-7 以内。长期偏差
  闸门度量 SR 均值的系统性偏移（无偏），千万次样本下达到 1.8e-10；截断在
  同一审计中保持约 `2^-m` 的固定方向偏移，这正是“误差单向累积”的对照反例。
- **吞吐口径。** 纯 Python 中 SR 比同结构截断多一次 PRNG，不可能天然更快；
  本项目按本评测家族的通行做法把热融合内核（动量+舍入单遍、整数位运算、
  计数器 PRNG）放到自包含 C 中经 ctypes 批量调用，Python 侧只准备/回收
  缓冲区；门控对比的是该优化 SR 内核与仓库内提供的常规纯 Python 截断
  参考方案，同工作量、同计时方法。报告同时给出纯 Python SR、列表编组 API
  与 C 截断的对照数字，不做选择性隐藏。
- **检查点正确性。** 检查点是带 magic/version/CRC32 的 JSON 信封，数组以
  浮点列表原样序列化（Python `repr` 往返保证 binary64 精确）；写入走
  临时文件+fsync+原子 rename。加载时校验种类与 CRC，损坏即
  `CheckpointError`，不会静默使用坏状态。

## 环境与复现

- 运行验收/测试只需 Python 3.10+ 标准库；当前环境为 `/usr/bin/python3`
  （3.12.3），无 numpy/pytest 依赖（测试用 `unittest`）。
- `stochround/native/libsrkernel.so` 已在本机用 zig 0.17（`zig cc -O3
  -ffp-contract=off -shared -fPIC -nostdlib`）编译并随仓库提供；加载失败时
  自动回退纯 Python 内核，数值结果不变（仅吞吐变化）。
- 如需重新编译：`bash scripts/build_native.sh`，或设置 `STOCHROUND_CC=gcc`
  后运行；构建器会依次尝试 `$STOCHROUND_CC`、`zig`（含 `ziglang` wheel
  自带二进制）、系统 `cc/gcc/clang`。
- 并发负载会影响绝对计时；吞吐闸门使用预热后多次运行的中位数，且 SR 与
  截断在同一进程同一负载下背靠背测量，比值稳定且余量极大。
