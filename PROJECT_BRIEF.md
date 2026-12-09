# 项目简报：frequent-candidates

## 目标与范围

- 从空仓库交付高频候选项摘要库，满足阈值对象零漏报、频数误差 ≤1% 总更新量、
  10M updates/s、固定小状态、显式重置和多分片合并。
- 提供 C++17 原生内核、C ABI、Python 标准库包装、单元测试、独立验收和基准。

## 关键文件

- `include/frequent_candidates.hpp`：`MisraGriesSummary<Key>`、惰性全局递减、
  最小堆、快照和加权合并压缩。
- `src/c_api.cpp`：`fcs_u64_*` 与 `fcs_bytes_*` C ABI。
- `frequent_candidates/api.py`：`FrequentCandidateSummary`、`Candidate`、
  `merge_shards()`、`report_threshold()`、reset/context manager。
- `acceptance.py`：构建、单测、10M×8 分片对拍、重置、重复合并、内存和吞吐门禁。
- `bench/benchmark.py`、`bench/memory_check.py`、`src/bench.cpp`：性能/资源证据。

## 数据流与接口

- 批量键 → Python 数组/list/bytes → ctypes → C++ `add_batch` → 固定 K 槽 MG。
- `candidates()` 返回按计数降序的 `(key, count, error_bound)`；
  `report_threshold(T)` 用 `count + bound >= T` 保留可能过阈候选。
- 分片摘要通过 `merge()` 或 `merge_shards()` 合并；同键计数相加并压缩回 K 槽。
- `reset()` 清空当前 epoch；`total_updates` 与误差分母均从 0 重新开始。

## 构建与验证命令

- `bash build.sh` 或 `make build`
- `python3 -m unittest discover -s tests -v`
- `python3 acceptance.py`
- `bash run_all_tests.sh`

## 当前结果

- 单元测试：9/9 通过。
- 完整验收：18/18 通过，报告在 `artifacts/acceptance_report.json`。
- 10M 更新、8 分片、阈值 100,000：全部必需对象召回；最大候选误差 14,580
  （允许 100,000）；合并后候选数 ≤512 且键唯一。
- 吞吐：最终 `run_all_tests.sh` 中 Python/ctypes 中位 23.11M/s；C++ 内核中位 24.65M/s，均高于 10M 门禁。
- 内存：`K=512`、D=200,000 时槽位/基数=0.00256；native 状态估算约 50 KB；
  `/proc/self/status` 的 VmHWM 约 18 MB。

## 剩余风险

- 通用任意绝对阈值若小于 `ceil(N/(K+1))`，任何 K 固定摘要都不能给出无条件召回；
  当前默认 K=512 和验收阈值（1% N）有充分余量，文档明确了参数条件。
- 跨进程序列化尚未提供独立格式；当前多片合并覆盖同进程/同机多个摘要对象。
- 性能数字来自共享容器中的单次验收，正式评测应保留多轮中位数门禁。
