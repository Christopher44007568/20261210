# 20261210

多 worker 图像增强与检测框几何对齐管线。覆盖随机裁剪、水平翻转、独立
x/y 缩放与居中填充，并在整条链路上保持图像张量、xyxy 检测框、有效掩码
与样本计数严格对齐。

## 设计要点

- **同一随机语义**：每个样本的 RNG 由
  `numpy.random.SeedSequence([base_seed, sample_index])` 派生，随机数按
  固定顺序抽取（裁剪 → 翻转 → x/y 缩放）。样本 `i` 的结果只取决于
  `(base_seed, i)`，与 worker 数、调度顺序、到达顺序无关。
- **有界乱序 + 按序交付**：输入/输出队列容量均有上界（默认
  `2 * num_workers`），父进程按样本序号重排后交付，不允许丢弃或重复
  样本。
- **小目标不丢弃**：框有效性仅由裁剪/变换后的几何面积决定，没有最小
  尺寸过滤；亚像素框按真实坐标保留，仅当完全落到裁剪窗口外才置无效，
  并同步更新掩码。
- **填充语义固定**：缩放后的图像居中贴到目标画布，空余区域填
  `fill=114`，框按相同偏移平移并 clip 到画布，框与像素走同一几何。
- **确定性缩放**：自带分块双线性插值（边缘 clamp、float32 行向量化），
  不依赖第三方图像库版本；仅保留一个 4 行宽的 float32 混合缓冲，数值在
  所有进程间逐位一致。
- **临时内存记账**：`MemoryAccountant` 只统计管线内部 scratch 缓冲，
  输入样本与交付结果属于负载、不计入；输出缓冲预分配并跨样本复用。

## 目录结构

- `augment/rng.py`：按样本派生的确定性 RNG
- `augment/boxes.py`：裁剪/翻转/缩放/偏移的框几何与掩码同步
- `augment/transforms.py`：增强配置、分条双线性缩放、完整管线
- `augment/dataset.py`：含小目标的合成检测数据集
- `augment/pipeline.py`：单机参考实现与多 worker 进程池
- `tests/`：几何、缩放、对齐、一致性、确定性、内存与生命周期测试
- `bench/benchmark.py`：吞吐/内存基准与跨实现 parity 校验

## 运行

本机无系统级 numpy/pip，仓库根目录的 `run_tests.sh` 会使用用户目录下
解压的本地 numpy（`~/pylibs`，通过 `LD_LIBRARY_PATH` 加载 blas/lapack）：

```bash
./run_tests.sh
```

或手动：

```bash
export PYTHONPATH=$PWD:$HOME/pylibs/usr/lib/python3/dist-packages
export LD_LIBRARY_PATH=$HOME/pylibs/usr/lib/x86_64-linux-gnu/blas:\
$HOME/pylibs/usr/lib/x86_64-linux-gnu/lapack:\
$HOME/pylibs/usr/lib/x86_64-linux-gnu
python3 -m unittest discover -s tests -v
python3 bench/benchmark.py
```

## 验收结果（本机 16 核，4 worker，48 样本）

- 单机参考与多 worker：图像逐位一致，检测框最大绝对误差 `0.0`
  （门槛 `1e-5`），掩码、有效计数、样本数完全一致，重复运行不变。
- 吞吐：参考 `185.1 samples/s` → worker 池 `587.5 samples/s`，约
  `3.17x`（门槛 `2x`）。
- 峰值 scratch：`567108` 字节，占 `1.5 × 最大样本` 预算
  （`778584` 字节）的 `0.73`。

## 语义红线

不通过丢弃过小框、改变填充语义或重复样本换取加速；任何图像数值正确但
边界框漂移的结果都视为失败，测试对框坐标做逐样本数值断言。
