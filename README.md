# Packed Short-Sequence Training Module

从零实现的变长短序列打包训练模块。它把多条带边界的短序列压缩到同一个
一维 token 流中，同时保证位置编号、分段注意力和逐 token 归一化彼此隔离，
并与普通 `(B, T, D)` 填充路径逐样本对齐前向值、输入梯度和参数梯度。

## 需求映射

| 验收要求 | 实现与证据 |
| --- | --- |
| 位置隔离 | `packed_sequences/modules.py` 的 `PositionEmbedding` 按段生成 `0..L-1` 位置 ID；排序后同长度段组成连续 group |
| 注意力不跨样本 | `SegmentedAttention` 把每个长度 group reshape 成 `(G, H, L, Dh)`，由 SDPA 的 batch 维隔离；参考路径使用显式 key padding/causal mask |
| 归一化隔离 | `IsolatedLayerNorm` 只在最后隐藏维归约，不在序列维或样本维统计 |
| 前向/反向误差 `<1e-6` | `tests/test_correctness.py` 在 9 组边界网格上比较输出、输入梯度和全部参数梯度；float64 最坏绝对误差约 `8.9e-16`，证据见 `artifacts/acceptance-correctness.json` |
| 空序列/边界/尾部填充 | `PackedLayout.offsets` 用重复偏移表示空样本；测试覆盖全空批、混合空样本、长度 1、额外尾部列、causal 和稳定排序映射 |
| 单样本梯度不串扰 | `tests/test_loss.py::test_each_sample_gradient_matches_without_boundary_crosstalk` 对每个样本单独求导，并断言该样本外梯度严格为零 |
| 损失分母不失真 | `PackedTokenLoss` / `packed_cross_entropy` 直接在有效打包 token 上使用 `ignore_index` 均值；测试核对非忽略标签计数和逐样本损失和 |
| 速度 `>=1.8x` | `packed_sequences/benchmark.py` 交错成对计时；默认剖面实测约 `2.71x`，`artifacts/acceptance-benchmark.json` |
| 填充率 `<5%` | 规范紧凑打包不写入 padding，`packed_padding_ratio=0`；普通填充基线的浪费率仅作为对照报告 |
| 附加索引 `<=20%` 输入长度 | 默认工作负载路由索引 4813 个元素 / 26400 token = `18.23%`；按字节计仅占激活张量约 `0.57%` |
| 允许移动样本位置 | `PackedLayout.create(sort_by_length=True)` 稳定按长度排序，`order` 保存原样本映射，`unpack_packed` 可恢复原顺序 |

## 目录

- `packed_sequences/layout.py`：`PackedLayout`、`GroupPlan`、`PackedBatch`、`pack_padded`、`unpack_packed` 和索引资源核算。
- `packed_sequences/modules.py`：位置嵌入、隔离 LayerNorm、分段注意力、普通填充参考核心、打包/填充核心模块和带 FFN 的完整 Transformer 块。
- `packed_sequences/loss.py`：打包交叉熵、逐样本损失和有效标签计数。
- `packed_sequences/benchmark.py`：确定性工作负载、交错计时、资源核算和退出码门。
- `tests/`：布局映射、数值等价、损失分母、单样本梯度隔离和性能门测试。
- `run_all_tests.py`：一键运行全部 unittest，随后运行正式性能门。
- `benchmarks/throughput.py`：命令行性能/资源入口，支持 `--json`。
- `artifacts/acceptance-correctness.json`、`artifacts/acceptance-benchmark.json`：本机验收证据。

## 快速使用

```python
import torch
from packed_sequences import (
    PackedSequenceModule,
    PaddedSequenceModule,
    PackedTokenLoss,
    pack_padded,
    unpack_packed,
)

lengths = torch.tensor([0, 2, 5, 1, 7, 3])
B, T, D, V = 6, 9, 32, 128
x = torch.randn(B, T, D)
targets = torch.randint(0, V, (B, T))
targets[torch.arange(T)[None, :] >= lengths[:, None]] = -100

batch = pack_padded(x, lengths, targets=targets)
packed_model = PackedSequenceModule(D, num_heads=4, max_position=T + 2)
padded_model = PaddedSequenceModule(D, num_heads=4, max_position=T + 2)
packed_model.load_state_dict(padded_model.state_dict())

packed_hidden = packed_model(batch.tokens, batch.layout)
logits = torch.nn.Linear(D, V)(packed_hidden)
loss = PackedTokenLoss(ignore_index=-100)(logits, batch.targets)
loss.backward()

padded_hidden = padded_model(x, lengths)
restored = unpack_packed(packed_hidden, batch.layout, max_length=T)
```

打包后样本可按长度重排；`batch.layout.order[j]` 是第 `j` 个打包段对应的原始样本编号。若训练损失直接在 `batch.targets` 上计算，就不需要先解包；需要逐样本对比或恢复原批顺序时使用 `unpack_packed`。

## 运行验证

本机环境为 Ubuntu 24.04、Python 3.12、PyTorch 2.15.0 CPU、16 个逻辑 CPU。仓库的启动脚本会在默认解释器未配置用户级 `site-packages` 时自动加入本机已有的 PyTorch 路径。

```bash
python3 run_all_tests.py
python3 benchmarks/throughput.py --warmup 10 --iterations 40 --threads 8
python3 benchmarks/throughput.py --json --warmup 10 --iterations 40
```

在当前容器中，系统 Python 的用户级站点目录被重定向；若直接使用 pytest，需要把已有 PyTorch/pytest 目录加入 `PYTHONPATH`。一键入口 `run_all_tests.py` 和 `benchmarks/throughput.py` 已自动处理该引导。

只运行回归测试：

```bash
python3 run_all_tests.py --no-benchmark
PYTHONPATH=/home/hj/userfeedback2/uid5-0097:/home/hj/.local/lib/python3.12/site-packages \
  python3 -m pytest -q
```

## 验收数值

正确性网格使用 float64 判定严格等价；测试中的 float32 契约也要求前向、输入梯度和参数梯度最大绝对误差均小于 `1e-6`。实际报告：

- float64 网格最坏：前向 `8.88e-16`，输入梯度 `2.78e-16`，参数梯度 `8.88e-16`。
- float32 契约：前向 `2.38e-7`，输入梯度 `3.73e-9`，参数梯度 `1.49e-8`。
- pytest：`12 passed, 10 subtests passed`。

性能默认工作负载使用长度剖面 `[2, 4, 8, 12, 16, 24]`，每个长度 400 条：

- `B=2400`，最大长度 `24`，有效 token `N=26400`。
- 普通填充 token 数 `57600`，其填充浪费 `54.17%`；打包路径额外填充为 `0`。
- 路由索引元素 `4813`，`4813 / 26400 = 18.23%`。
- 40 轮交错成对计时的一次 JSON 证据：填充中位 `40.66 ms`，打包中位 `15.01 ms`，加速 `2.709x`；成对中位 `2.710x`，P10 `2.562x`。
- 性能门阈值固定为 `speedup >= 1.8`、`packed_padding_ratio < 0.05`、`index_overhead_ratio <= 0.20`；任一不满足时 `benchmarks/throughput.py` 退出码为 `1`。

## 实现口径

- 参考路径是标准 PyTorch `scaled_dot_product_attention` + 显式 additive padding mask；打包路径不使用近似注意力、不裁剪 softmax、不改变缩放。
- 两套模块使用相同的参数名和初始化结构，测试直接 `load_state_dict` 后比较。
- 损失均值的分母始终是未被 `ignore_index` 忽略的有效标签数；空样本和全忽略标签不会改变分母。
- 性能计时包含模块前向和反向，不包含一次性数据构造；基准通过交错执行和中位数降低共享 CPU 噪声。
- 该实现为 CPU 原生 PyTorch；同一代码可在 CUDA 上运行，但本仓库的性能门证据来自 CPU 容器。
