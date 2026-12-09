# paged-index · 有序键值页索引（C++17，零第三方依赖）

从空项目构建的内存型**有序键值页索引**：分页 B+ 树 + 叶子链 + 页摘要路由，
面向“空树 / 删除至空、频繁插入删除、长范围扫描、非常小页容量、更新与遍历
并发”的核心场景。所有结构操作都是真实的页分裂 / 合并 / 借位 / 根收缩，
不做全量排序，也不保留删除版本或墓碑。

一键验收：

```bash
./run_acceptance.sh          # 干净构建 + 全部测试 + p99/资源闸门 + 矩阵 + JSON 报告
PI_RUN_SANITIZERS=1 ./run_acceptance.sh   # 额外跑 ASan/UBSan + TSan
```

最近一次在本容器（WSL2 Ubuntu 24.04，AMD Ryzen 7 9700X，GCC 13.3）的结果：

| 闸门 | 要求 | 实测（`--capacity 8`，100k 请求） | 结论 |
| --- | --- | --- | --- |
| 10 万请求 p99 | `< 200 µs` | **0.21 µs**（p50 0.14，p95 0.18，max 24.4 µs） | 约 950 倍余量 |
| 索引资源峰值 / 净数据 | `≤ 2.5×` | **1.835×**（峰值 3.52 MB / 净数据 1.92 MB，120k 条） | 通过 |
| 长范围扫描 | 有序、完整、无悬挂 | 96,423 条全扫描 ~0.88 ms，约 109–165 M 条/s，`verify` 通过 | 通过 |
| 正确性 | 随机差分 / 小容量矩阵 | `test_core` **914,222** 项检查 0 失败（容量 2/3/4/5/8/16 × 6 种子） | 通过 |
| 并发 | 更新 + 遍历 | `test_concurrency` 正常 **14,013** / 快速 3,613 项 0 失败；ASan/UBSan、TSan 0 报告 | 通过 |
| C ABI / Python | 契约 | `test_c_api` 15,027 项 0 失败；Python ctypes 5 个 unittest 通过 | 通过 |

机器与负载变化会改变绝对值，但 p99 相对 200 µs 有三个数量级余量，资源比由
确定性的负载与记账得出。报告见 `artifacts/acceptance-report.json`、
`artifacts/benchmark-report.json`、`artifacts/capacity-matrix.json`，
原始日志在 `artifacts/logs/`。

## 需求对照

| 题目要求 | 实现位置 | 自动验证 |
| --- | --- | --- |
| 空树、删除至空后可重建 | 根为容量内空叶子；最后一个叶子删空即回到规范空状态；根内部最后一个分隔符移除时收缩为唯一子节点 | `empty_tree_contract`、`single_key_lifecycle`、`delete_all_returns_to_empty_and_rebuilds`（4 种容量删 4000 键至空再重建） |
| 频繁插入删除 | 叶子满则按 C+1 临时序列均分分裂；内部满则提升中点并向上传播；删除触发借位旋转或合并，并逐级向上再平衡 | `randomized_differential_matrix`（6 容量 × 6 种子 × 12000 操作，与 `std::map` 逐拍比对）、`tiny_domain_heavy_churn_forces_merge_paths`（域仅 12 键、60k 操作） |
| 长范围扫描且必须有序 | 路由下降到起始叶子后沿 `next` 叶子链顺序读取；区间 `[lo,hi]` 闭区间；回调与向量两种 API 都按升序 | `sequential_insert_long_scan_and_ranges`（100k 顺序键 + 12 组边界区间 + 流式早停）、基准扫描顺序/`verify` 检查 |
| 非常小的页容量 | 容量运行时配置且最小为 2；页内数组按容量紧凑布局；容量 2/3 走通极端分裂/合并/旋转 | 上述矩阵含 `cap=2`；并发与 sanitizer 快速档使用 `cap=2`；容量矩阵报告 cap=2/4/8/16 的 p99 与资源比 |
| 并发更新与遍历：键值连续、无悬挂 | 索引级 `std::shared_mutex`：写独占、扫描/点查共享；整段扫描持有共享锁，看到单一一致状态；结果以**值拷贝**返回，回调期间引用有效 | `concurrent_delete_visibility_under_split_merge_churn`（不相交删除分片 + 高区间插入 + 3 扫描线程 + 并发 `verify`）、`concurrent_disjoint_owners_final_oracle`、`concurrent_shared_hot_key_contention`；TSan/ASan |
| 删除项在所有后续页扫描中消失 | 删除为物理移除（`memmove` + 计数递减），无墓碑/版本；删除提交后同一线程立即 `get` 与 `scan(k,k)` 断言缺失；不相交分片保证无其他线程重插 | 并发用例每个删除后两项可见性断言；`test_core` 删除后全量/区间比对 |
| 10 万请求 p99 < 200 µs | `bench/bench_p99.cpp` 对恰好 100,000 个混合请求逐请求 `steady_clock` 计时，最近秩百分位；闸门写在 JSON 与退出码 | `run_acceptance.sh` 第 6 阶段；`artifacts/benchmark-report.json` |
| 索引资源峰值 ≤ 净数据 2.5× | 页帧来自 slab 页池，逐字节记账（页池 slab + 元数据向量容量 + Impl），维护 `peak_index_bytes` 与 `peak_net_data_bytes` 高水位，比值入报告 | 基准 `resource.pass`；`acceptance_report.py` 闸门 |
| 页摘要可接受；不得每次全排序或保留删除版本 | 内部页分隔符就是页摘要（路由键），分裂/借位/删除最小键时刷新；热路径只在容量 C 的小数组内二分/移位，绝不全局排序；删除即物理删除 | 代码审查 + `verify` 不变量 + 差分测试 |
| 只保证最终集合而范围扫描乱序仍失败 | 扫描严格按叶子链与键序产出，测试对每次全量/区间扫描做严格升序、唯一、与 `std::map` 逐元素比对 | 所有差分与扫描测试 |

## 设计概要

### 页结构

* 键/值固定为 `uint64_t`，净数据 = 16 字节/条；公共 C++ 类型别名 `pi::Key`、`pi::Value`。
* 每个页帧以 16 字节 `PageHeader` 开头（`id / count / kind / child_kind / next / prev`），
  其后是紧凑数组：
  * 叶子页：`Entry entries[C]`（`Entry{Key,Value}`，16 字节，天然对齐），
    并通过 `next/prev` 组成全局有序双向叶子链；
  * 内部页：`Key seps[C]` 分隔符（页摘要）+ `uint32_t children[C+1]` 子页 id。
* 页帧由两个 `FramePool`（叶子/内部各一）按 `frames_per_slab`（默认 128）
  个定长帧组成的大 slab 分配；释放的页 id 进入空闲表复用，slab 高水位即峰值页数。
  这样既没有每页 malloc 开销，也让资源记账精确到字节。

### B+ 树不变量（`PagedIndex::verify` 强制校验）

* 所有叶子同高；叶子内键严格升序、唯一；叶子链顺序与 DFS 叶子顺序完全一致，
  首尾 `prev/next = INVALID`，相邻叶子键界有序。
* 内部页分隔符严格升序；路由约定为 `upper_bound(seps, key)` 选择子节点，
  因此 `seps[i]` 是右侧子树的路由下界：校验
  `max(child[i]) < seps[i] <= min(child[i+1])`（允许删除再平衡后短暂滞后的
  合法摘要，但分隔符绝不能高于右子树最小值——那会跳过子树）。
* 可达页数与存活计数器一致，无环、无重复访问、无孤儿页。

### 写入与删除

* **插入**：下降到叶子；键已存在则更新值；叶子未满则有序插入。
  叶子满（C 条 + 新条 = C+1）时在临时 `Entry[C+1]` 中排序，按 `left_n=(C+1)/2`
  均分写入旧页与新页，链入叶子链，以新右页最小键为提升分隔符插入父节点。
  父节点满时同样在临时 `C+1` 分隔符 / `C+2` 子节点序列上分裂，提升中点并
  逐级向上传播；根分裂则新建内部根。
* **删除**：定位并物理移除；若删掉的是叶子最小键且叶子仍有条目，沿
  “最左子节点链”刷新祖先摘要。叶子低于 `leaf_min=(C+1)/2` 时：
  兄弟有余量则借位（左兄弟取最大条目前插并更新父分隔符；右兄弟取最小条目
  尾插并移位、更新父分隔符与最左链摘要）；否则合并两叶并删除父分隔符，
  随后沿路径对内部节点做借位旋转或合并，直到根；根内部最后一个分隔符消失时
  收缩为唯一子节点。内部旋转的父边界更新严格按旋转方向取被移动子树的真实
  最小值（右兄弟借位时取其被移走的首个分隔符旧值）。

### 并发模型

* 单个 `std::shared_mutex` 保护整棵索引：`put/erase` 取独占锁；
  `get/scan/verify/dump/size/stats` 取共享锁。
* 范围扫描在**整个遍历期间**持有共享锁，因此并发写不能改变扫描所见的树状态；
  `scan()` 返回拥有的 `std::vector<Entry>` 拷贝，流式回调中的引用仅在回调期间
  有效——调用方不会拿到悬挂引用。
* 这是“单索引级读写锁”的经典高正确方案：临界区都是微秒级内存操作，
  单线程 100k 请求 p99 亚微秒；并发正确性由 TSan/ASan 与多线程压力测试背书。

### 资源记账

`Stats` 同时给出当前值与生命周期高水位：`page_pool_bytes`（slab 实际字节）、
`metadata_bytes`（空闲 id 向量容量等）、`index_bytes`、`peak_index_bytes`、
`peak_net_data_bytes = max(live_entries)*16`、`peak_resource_ratio`。
验收闸门使用高水位比值 `peak_index_bytes / peak_net_data_bytes`。
基准负载为 120k 个**随机顺序**键构建 + 100k 混合请求（40% 点查 / 30% 写 /
30% 删），并在计时前做预热与恢复，保证闸门测量的是稳态峰值而非启动碎片。

容量矩阵的诚实说明：cap=2 时树接近二叉（每叶约 1–2 条、内部页数量与叶页同阶），
固定页头与层级使峰值比约 3.5×，超过 2.5×；这是极小扇出的固有空间代价。
题目要求的“非常小页容量”作为**正确性/并发极限场景**由 cap=2 测试覆盖；
定量 2.5× 闸门在默认 cap=8（每页 8 个 KV，已是典型 B+ 树页容量的数十分之一）
下为 1.835×，cap=4 也为 2.299×。所有容量的 p99 都远低于 200 µs。

## 目录结构

```text
include/paged_index.hpp      C++17 公共 API（pi::PagedIndex / Config / Stats）
include/paged_index_c.h      稳定 C ABI（供 Python/其他语言/外部 harness 调用）
src/paged_index.cpp          页池、B+ 树分裂/合并/旋转、并发锁、扫描、校验、记账
src/c_api.cpp                C ABI 实现
src/pi_cli.cpp               命令行 demo / 手工探针
bench/bench_p99.cpp          100k 请求 p99、资源比、长扫描、容量矩阵、JSON 报告
tests/test_framework.hpp     零依赖微型测试框架
tests/test_common.hpp        随机数、差分比对、校验辅助
tests/test_core.cpp          空树/删空/顺序长扫/随机差分/小域 churn/容量矩阵
tests/test_concurrency.cpp   并发删除可见性、不相交属主预言机、热点竞争
tests/test_c_api.cpp         C ABI 契约与空指针防护
python/paged_index.py        标准库 ctypes 绑定（无第三方依赖）
python/tests/test_abi.py     Python unittest
scripts/acceptance_report.py 汇总 JSON 闸门报告
scripts/run_sanitizers.sh     ASan/UBSan + TSan 复现
run_acceptance.sh            一键验收入口
Makefile                     构建静态/共享库、测试、基准、CLI、sanitizer
artifacts/                   验收 JSON 报告与日志（运行后生成）
```

## 构建与使用

```bash
make                 # 构建 build/libpaged_index.a、.so、测试、基准、CLI
make test-core       # 仅运行 C++ 核心测试（也可直接 ./build/test_core）
make test-conc       # 并发压力（PI_STRESS_FAST=1 可缩短）
make test-capi       # C ABI 测试
make benchmark       # 等价 ./build/bench_p99 --capacity 8 ...
./run_acceptance.sh  # 全量验收并写 artifacts/acceptance-report.json
./scripts/run_sanitizers.sh
```

C++ 用法：

```cpp
#include "paged_index.hpp"
pi::PagedIndex idx(pi::Config{/*page_capacity=*/8});
idx.put(1, 100);                 // true=新键，false=更新
pi::Value v;
idx.get(1, &v);                  // v == 100
for (const auto& e : idx.scan(0, 1000)) { /* e.key, e.value 严格升序 */ }
idx.erase(1);
std::string report;
bool ok = idx.verify(&report);  // 结构不变量诊断
```

C ABI / Python：

```python
from paged_index import PagedIndex
with PagedIndex(page_capacity=8) as idx:
    idx.put(1, 100)
    assert idx.get(1) == 100
    assert idx.scan(0, 10) == [(1, 100)]
    assert idx.erase(1)
```

也可直接用 `include/paged_index_c.h` 的 `pi_create/pi_put/pi_get/pi_erase/
pi_scan_range/pi_verify/pi_destroy`，回调按升序接收 `const pi_entry*`，
回调返回非 0 可提前停止。

## 设计边界

* 当前键/值为 `uint64_t`（题目未指定类型，固定宽度使“净数据”与资源记账
  可精确核验；页布局与算法不依赖具体键长，后续可泛化）。
* 索引为**内存态**、单进程、以索引级读写锁提供线程安全；不涉及持久化与崩溃恢复。
* 资源记账统计本库页池/元数据的显式分配；进程 RSS 另在基准 JSON 中给出
  （cap=8、120k 条时约 10 MB）作为旁证。
