# 20261210

Repository initialized for 20261210.

## mixed_collective — 混合精度集合通信层

独立新建的集合通信层，支持 BF16 / FP16 / FP32 rank 共存的 allreduce(sum)。

### 设计

- **原生线格式**：每个 rank 以自己的 dtype 分块发送（BF16 以 uint16 位模式存储，
  接收端移位解码为 FP32）。三种 dtype 向 FP32/FP64 的 widening 都是精确的，
  线上没有任何截断。
- **更宽累加状态**：分块部分和在 FP64 累加器中归并；输出 dtype 显式声明
  （默认 float64），不存在静默截断，结果不随输入 dtype 组合变化。
- **确定性**：到达的分块先按固定 rank 序重排再累加，因此结果比特与每个元素的
  接收次数都与到达顺序无关（每元素每 rank 恰好接收 1 次）。
- **有界工作内存**：按最大输入张量的 10% 切片流水（硬上限 15%），空张量、
  非连续（strided/转置）布局、奇数长度都走同一条分块路径。
- **传输可插拔**：`LocalTransport` 用真实内存拷贝模拟线上字节，并按标准
  α-β 模型（latency + bytes/bandwidth）计费，可注入乱序投递。

### 布局

- `mixed_collective/dtypes.py` — dtype 描述与精确转换（BF16 位运算）
- `mixed_collective/tensor.py` — 张量封装（显式 dtype 校验，拒绝隐式重解释）
- `mixed_collective/transport.py` — 本地传输（α-β 计费、乱序、接收计数）
- `mixed_collective/engine.py` — 分块混合精度 allreduce
- `mixed_collective/baseline.py` — 基线：先整体转 FP64 再通信
- `mixed_collective/reference.py` — longdouble 高精度参考路径

### 运行

```bash
PYTHONPATH=. python3 -m unittest discover -s tests   # 11 项正确性/确定性/内存测试
PYTHONPATH=. python3 benchmarks/bench_allreduce.py   # 速度/内存/数值三项闸门
```

基准（4 rank，BF16+FP16+FP32+FP32，3,999,997 元素，含非连续 rank，
1 GB/s 链路）：比"先整体转换再通信"快约 38–42%（要求 ≥35%），
额外工作内存为最大输入的 10%（要求 <15%），与统一高精度路径最大偏差
约 1.2e-7（要求 ≤1e-6），三项同时成立。
