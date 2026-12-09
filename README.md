# 稳定分区批处理内核

零第三方依赖的 C++17 头文件库，按动态谓词把一批记录稳定划分为“谓词为真”和“谓词为假”两组。输出向量仍使用同一段连续存储，布局为：

```text
[ 谓词为真的记录，按原始下标升序 ][ 谓词为假的记录，按原始下标升序 ]
```

边界由 `Report::true_count` 给出。空输入、空字符串记录、重复键、重复整记录、谓词异常位置、非整除尾块、move-only 类型和 `shared_ptr` 所有权转移均有差分测试。

## 快速开始

```bash
./run_tests.sh
./build/quickstart
make benchmark
./run_all.sh
```

`./run_tests.sh` 会构建测试和示例并运行约 2660 万项断言。`./run_all.sh` 依次执行功能测试、ASan/UBSan、TSan、三组基准和验收报告生成，结果写入 `artifacts/acceptance-report.json`。

仅构建：

```bash
./scripts/build.sh
g++ -std=c++17 -O3 -pthread -Iinclude your_app.cpp -o your_app
```

## 库接口

核心类型位于 `stable_partition/stable_partition.hpp`，命名空间为 `stable_partition`。

```cpp
struct Options {
    unsigned threads = 0;              // 0 表示自动使用 min(hardware_concurrency, 16)
    std::size_t block_records = 4096; // 内部向上对齐到 64
};

struct Report {
    Status status;                     // Ok / PredicateError
    std::size_t true_count;
    std::size_t false_count;
    std::optional<ErrorInfo> error;
    Metrics metrics;
};

template <class T>
class StablePartitionKernel {
public:
    explicit StablePartitionKernel(Options options = {});

    template <class Predicate>
    Report partition(std::vector<T>& records, Predicate predicate);
};

template <class T, class Predicate>
Report stable_partition_parallel(std::vector<T>& records,
                                 Predicate predicate,
                                 Options options = {});

template <class T, class Predicate>
void stable_partition_strict(std::vector<T>& records,
                             Predicate predicate,
                             Options options = {});
```

`StablePartitionKernel` 持有可复用的分类位图、块计数、前缀偏移和一个记录规模的散射缓冲；连续批次重复调用时不会反复分配完整工作区。一次性调用也可以直接使用 `stable_partition_parallel`。

最小示例见 `examples/quickstart.cpp`：

```cpp
stable_partition::StablePartitionKernel<Record> kernel(
    stable_partition::Options{0, 4096});
auto report = kernel.partition(
    records, [](const Record& record) { return record.key % 2 == 0; });
```

## 稳定性与错误语义

算法分三个阶段：

1. 并行按块求谓词，把每个下标的真假写入位图，并记录每块真记录数和首个异常。
2. 对块计数做前缀和，得到每个块在真组、假组中的固定目标偏移。
3. 各块按原始下标升序扫描，把记录移动到互不相交的目标区间；最后与调用方向量交换存储。

块内游标只按同组记录递增，块 `b` 的目标区间严格接在更早块的同组记录之后。线程只通过原子计数器领取块，写各自的块元数据和不相交输出区间，因此并行调度不会改变组内顺序。

谓词抛出异常时：

- 汇总所有块的首个异常，`Report::error->index` 是最小的失败原始下标。
- `error->message` 保存 `std::exception::what()`，`first_exception` 保留 `std::exception_ptr`。
- 异常路径在分配散射缓冲和交换向量之前返回，调用方输入保持原样，不会删除或移动失败位置之后的记录。
- 需要标准异常风格时使用 `stable_partition_strict`，它抛出 `PartitionPredicateError`，其 `index()` 返回失败位置。

测试覆盖首条、末条、64/4096 边界、块内位置、多个失败点和 250007 条大尾块，并把最终序列与 `std::stable_partition` 的完整结果逐项比较。

## 所有权

内核直接在原向量与有界散射缓冲之间移动元素，不保存记录的裸引用或额外指针表。测试使用 `std::unique_ptr` 记录验证 move-only 类型，并使用 `std::shared_ptr<int>` 验证分区后每个指针的 `use_count()` 仍为 1。普通可拷贝记录的移动在优化编译下等价于必要的数据复制；`shared_ptr`、`unique_ptr` 等所有权句柄按移动语义转移，不会留下重复引用。

## 性能与内存

基准程序使用相同输入、相同动态谓词和相同轮次比较本内核与单线程 `std::stable_partition`。每轮计时前把输入恢复到工作向量，计时包含内核的并行分类、前缀计算、散射和存储交换；基准中位数由 9 轮测量得到，另有 3 轮预热。

散射阶段对可平凡拷贝记录使用 x86-64 非临时 64 位写，避免目标缓存行的读-for-所有权流量；`std::string`、`unique_ptr`、`shared_ptr` 等非平凡或 move-only 记录仍走移动赋值，不做字节拷贝。

本机为 AMD Ryzen 7 9700X（8 核 16 线程）、Ubuntu 24.04、g++ 13.3，编译参数 `-std=c++17 -O3 -march=native -pthread`。

| 负载 | 记录数 | 记录大小 | 内核中位吞吐 | `std::stable_partition` 中位吞吐 | 中位加速比 | 额外内存/记录存储 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `r32-heavy` | 8,388,608 | 32 B | 178.43 M records/s | 21.70 M records/s | 8.22× | 1.0046 |
| `r16-heavy` | 16,777,216 | 16 B | 229.25 M records/s | 23.73 M records/s | 9.66× | 1.0092 |
| `u64-heavy` | 16,777,216 | 8 B | 268.22 M records/s | 24.65 M records/s | 10.88× | 1.0183 |
| `u64-cheap` | 16,777,216 | 8 B | 1052.57 M records/s | 201.86 M records/s | 5.21× | 1.0183 |

对应机器可读报告：

- `artifacts/benchmark-report.json`：32 字节记录主闸门，`overall_passed=true`。
- `artifacts/benchmark-r16-heavy.json`：16 字节记录矩阵。
- `artifacts/benchmark-u64-heavy.json`：8 字节记录矩阵。
- `artifacts/benchmark-u64-cheap.json`：廉价取模谓词的通用带宽负载。

内存统计中的 `auxiliary_bytes` 包括一个 `T[n]` 散射缓冲、`ceil(n/64)*8` 字节位图、块元数据和两个前缀数组；比值低于 1.2。除这个有界记录规模缓冲外，其余工作内存只随块数增长。

可自行运行其他负载：

```bash
./build/bench_stable_partition --list
./build/bench_stable_partition --workload r32-heavy --n 8388608 \
  --threads 16 --warmup 3 --rounds 9 --json /tmp/report.json
```

支持的负载名为 `u64-cheap`、`u64-mix`、`u64-heavy`、`r16-cheap|mix|heavy`、`r32-cheap|mix|heavy`。`u64-cheap` 验证低计算量、内存带宽敏感场景；三组 `heavy` 负载验证更接近动态哈希谓词的场景。正确性测试覆盖廉价取模谓词和随机混合谓词。

## 验证结果

- 功能/差分测试：`26,609,378` 项检查，`0` 失败。
- ASan + UBSan：通过，无泄漏、无未定义行为报告，日志见 `artifacts/validation/asan.log`。
- ThreadSanitizer：通过，无数据竞争或死锁报告，日志见 `artifacts/validation/tsan.log`。
- 性能闸门：主负载 `r32-heavy` 为 8.22×；含廉价谓词在内的四份报告均高于 5×，内存比均低于 1.2。
- 机器汇总：`artifacts/acceptance-report.json`。

## 目录

- `include/stable_partition/stable_partition.hpp`：头文件内核、线程池、报告和错误类型。
- `tests/test_stable_partition.cpp`：边界、差分、异常、所有权、内存和重复调用测试。
- `benchmarks/bench_stable_partition.cpp`：多负载基准与 JSON 闸门。
- `examples/quickstart.cpp`：最小调用示例。
- `scripts/build.sh`：构建测试、基准和示例。
- `scripts/run_sanitizers.sh`：ASan/UBSan/TSan 检查。
- `scripts/run_benchmarks.sh`：生成三份正式基准报告。
- `scripts/make_acceptance_report.py`：汇总验收 JSON。
- `run_tests.sh`、`run_all.sh`、`Makefile`：常用入口。
