# frequent-candidates

从零实现的高频候选项摘要组件：C++17 有界 Misra–Gries 内核通过稳定 C ABI
暴露给 Python，零第三方运行时依赖。它面向持续数据流、突发热项、重复更新、
显式重置和多分片合并，目标是在固定小状态下保证阈值对象召回，并把频数误差
控制在总更新量的 1% 以内。

## 硬要求与实测

最新一键验收：`python3 acceptance.py`，结果写入
`artifacts/acceptance_report.json`；当前机器上 **18/18 项检查通过**。

| 要求 | 实现与证据 |
| --- | --- |
| 超过阈值对象不漏报 | 默认 512 个候选槽；MG 误差界约为 `ceil(N/(K+1))`，10M 更新时上界约 19,494（0.195% N）。验收用 `N=10,000,000`、阈值 `100,000`（1%）、10 个贴/超阈值对象和 500,000 次突发项，拆成 8 分片合并后全部召回。 |
| 频数误差 ≤ 总更新量 1% | 千万级 8 分片对拍中，所有候选的最大观测误差为 14,580，低于允许值 100,000；单元/压力测试覆盖随机、Zipf、突发、贴边和多分片。 |
| 同对象合并不重复计数 | 每个键在摘要中只有一条槽位；合并按键求和，快照无重复键。小用例中两个分片各含 `42×1000` 与 `42×2000`，合并结果为 `{42: 3000}`。 |
| 更新吞吐 ≥ 1000 万/s | C++ 内核均匀高基数负载中位约 24.3M/s；Python/ctypes 零拷贝 `array('Q')` 端到端中位约 22.9M/s（3 轮）。 |
| 状态 ≤ 活跃基数 2% 且不随历史增长 | 状态为固定 `K` 槽、固定堆/哈希容量和候选键存储；默认 `K=512`。200,000 活跃基数下槽位比例 0.256%， native 状态估算约 50 KB；处理 2M 与 10M 更新不增加保留状态。 |
| 重置与多分片 | `reset()` 清空槽位、哈希、堆、递减轮次和计数；分片摘要可顺序合并，合并结果仍是有界摘要。 |

性能数字来自本机 Ubuntu 24.04、g++ 13.3、Python 3.12、16 核环境；共享机器上
会有几个百分点波动，验收使用多轮中位数和固定 10M 闸门。

## 快速开始

```bash
bash build.sh
python3 examples/demo.py
python3 -m unittest discover -s tests -v
python3 acceptance.py
bash run_all_tests.sh
```

单独基准：

```bash
python3 bench/benchmark.py --n 10000000 --rounds 5
./build/freq_bench --workload uniform --n 10000000 --rounds 5 --json
python3 bench/memory_check.py --active-cardinality 200000 --updates 2000000
```

## Python API

```python
from frequent_candidates import FrequentCandidateSummary

summary = FrequentCandidateSummary(candidate_slots=512)
summary.update_many([101, 101, 202, 101])

for candidate in summary.report_threshold(threshold=2):
    print(candidate.key, candidate.count, candidate.error_bound)

shard_a = FrequentCandidateSummary(candidate_slots=512)
shard_b = FrequentCandidateSummary(candidate_slots=512)
shard_a.update_many(ids_a)
shard_b.update_many(ids_b)
merged = FrequentCandidateSummary.merge_shards([shard_a, shard_b], candidate_slots=512)

summary.reset()
```

- 默认 `key_kind="auto"`：Python `int` 且可放入 `uint64` 时走 C++ 整数快路径；
  `str`/`bytes` 自动走字节键引擎。
- 显式 `key_kind="uint64"` 可配合 `array.array("Q")` 零拷贝批量更新。
- `Candidate.count` 是保守的 MG 残余计数（下界），`error_bound` 是当前 epoch 的
  加性误差上界；`upper_count = count + error_bound`。
- `report_threshold(threshold)` 会返回算法可证明可能达到阈值的候选，因此不会因
  MG 向下压缩而过滤掉真实阈值对象；额外候选是允许的召回余量。
- 阈值按当前 epoch 的绝对更新次数解释；也可传
  `report_threshold(0, threshold_ratio=0.01)`。`reset()` 后分母和所有旧状态
  归零，不做后台自动重置。

## 算法与合并

核心是惰性 Misra–Gries 有界计数器：

- 每个摘要固定保留 `K` 个候选槽，不保存全部历史键。
- 键命中时只增加槽位逻辑计数；满表遇到新键时推进一次全局递减轮次，并用最小堆
  清理计数归零的槽。全局递减用 `tick - decrement_rounds` 惰性表示，避免每轮扫描
  全部 `K` 个计数器。
- 热路径哈希查找和计数递增为平均 O(1)；淘汰/堆维护为摊销 O(log K)；快照排序为
  O(K log K)。
- 合并时提取各分片的 `(key, count)`，同键求和，再把加权计数器集合做有界 MG
  压缩到同一 `K`。因此多分片结果只依赖各分片代表的更新多重集，同对象不会产生
  重复候选。
- 状态复杂度为 O(K + 保留键字节数)，与总更新量和总历史长度无关。

对于单摘要，标准 MG 界保证任何真实频数大于 `ceil(N/(K+1))` 的对象必在候选集合
中；默认 `K=512` 对 1% 阈值有超过 5 倍的误差余量。若调用方把 `candidate_slots`
设得过小（例如 `K<100`），理论误差界会大于 1%；面向本题硬指标的默认/验收配置为
`K=512` 或更大。

## 目录

```text
include/frequent_candidates.hpp   C++17 有界摘要模板与惰性堆
src/c_api.cpp                     extern "C" ABI（uint64 与 bytes 键）
src/bench.cpp                     纯 C++ 千万级吞吐基准
frequent_candidates/              Python ctypes API、候选模型与精确参考
tests/test_summary.py             9 个单元测试
acceptance.py                     18 项端到端验收与 JSON 报告
bench/benchmark.py                Python/ctypes 吞吐门禁
bench/memory_check.py             状态比例与 RSS 核查
examples/demo.py                  合并/重置演示
build.sh / Makefile               零依赖构建
artifacts/                        验收、基准和内存报告
PROJECT_BRIEF.md                  项目简报与当前验证状态
```

本项目只使用 C++ 标准库和 Python 标准库；构建需要 `g++`/`clang++` 与支持
C++17 的编译器。

Repository initialized for 20261210.
