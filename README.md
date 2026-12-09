# Paged KV Service

零第三方依赖的动态分页 KV 推理服务参考实现。它把请求动态进出、共享前缀、碎片回收、可变批次和 logits 批次不变性放在同一套确定性状态机中，并提供 `unittest`、可执行验收门、基准脚本和 HTTP API。

当前内核使用固定权重的小型确定性注意力模型和双精度 Python 浮点运算；页面、引用计数、前缀注册表、回收压缩、调度和 HTTP 服务都是真实可运行实现。接入真实模型时可替换 `paged_kv_service/model.py` 与 `kernel.py` 的 K/V 生成和注意力计算，分页/生命周期/验收层保持不变。

## 需求映射

| 需求 | 实现位置 | 自动验证 |
| --- | --- | --- |
| 动态请求进入、批处理和离开 | `paged_kv_service/service.py`、`paged_kv_service/server.py` | `tests/test_http_api.py`、`tests/test_equivalence.py` |
| 共享前缀且命中完全一致 | `paged_kv_service/prefix.py`、`service.py:_prefill`、`_publish_page` | `tests/test_prefix_lifecycle.py::test_prefix_acceptance_contract` |
| 批大小和批次组合变化时 logits 偏差 `< 1e-5` | `kernel.py` 按请求独立、按 token 顺序计算；`service.step` 只负责调度 | `tests/test_equivalence.py`，实测最大偏差 `0.0` |
| 离开请求的数据不得被后续读取 | `pages.py` 释放清零、代际失效；`service.release` 清除页表；`kernel.py` 只读 `valid_tokens` | `tests/test_prefix_lifecycle.py::test_departure_recycling_acceptance_contract` |
| 碎片回收和页整理 | `PagePool` 空闲复用、`scrub_free_pages`、`compact_address_space`；服务层原子重映射 | `tests/test_fragmentation.py` |
| 容量效率达到不复用方案 2 倍 | `acceptance.run_capacity_check` 对比共享/关闭前缀共享的同负载页数 | 实测 `2.1538x`，门限 `>= 2.0` |
| 缓存峰值 `<=` 活跃真实需求 `1.2x` | 按物理页字节和活跃 token KV 字节逐次快照 | 实测最大瞬时比值 `1.1429` |
| P95 响应 `< 120 ms` | `acceptance.run_latency_check` 与 `benchmarks/http_latency.py` | 中等规模进程内批步 P95 `23.21 ms`；HTTP 端到端 P95 `16.11 ms` |
| 不得全量复制共享页或淘汰在用页 | 前缀页通过同一 `KVPage` 对象和引用计数共享；压缩只重映射 ID；LRU 只释放注册表引用 | `test_prefix_cache_eviction_never_releases_active_page`、压缩校验和测试 |

## 快速运行

```bash
python3 -m unittest discover -s tests -v
python3 run_all_tests.py
python3 -m paged_kv_service --output artifacts/acceptance-report.json
python3 benchmarks/benchmark_dynamic_batch.py
python3 benchmarks/http_latency.py
python3 examples/quickstart.py
```

所有运行时功能只依赖 Python 标准库（Python `>= 3.10`）。`requirements.txt` 中仅列出可选的 `pytest`；使用标准库 `unittest` 不需要安装任何包。

启动 HTTP 服务：

```bash
python3 -m paged_kv_service.server --host 127.0.0.1 --port 8765
```

## 核心接口

```python
from paged_kv_service import KVConfig, PagedKVService

config = KVConfig(
    page_tokens=8,
    kv_heads=2,
    head_dim=8,
    vocab_size=64,
    seed=20261210,
    max_new_tokens=8,
    max_batch_size=32,
)
service = PagedKVService(config)

prefix = [(i * 7 + 3) % 64 for i in range(32)]
first = service.submit(prefix + [10, 20, 30], request_id="a")
second = service.submit(prefix + [11, 21, 31], request_id="b")

print(first.matched_prefix_blocks)   # 0：首个请求创建 4 个完整前缀页
print(second.matched_prefix_blocks)  # 4：第二个请求零拷贝命中同一组页

batch = service.step(["a", "b"])     # 任意批次组合；每个请求独立计算 logits
print(batch.logits_by_id["a"][:5])

service.reclaim_fragments()          # 回收空闲页并压缩页 ID/页表映射
service.release("a")                 # 释放请求页表；私有页清零并进入复用列表
service.release("b")
```

也可以关闭前缀共享作为不复用基线：

```python
baseline = PagedKVService(config, enable_prefix_sharing=False)
```

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/health` | 健康检查 |
| `GET` | `/v1/stats` | 页池、前缀表、请求数和延迟分位 |
| `POST` | `/v1/requests` | 提交 token 序列，body 为 `{"tokens": [...], "request_id": "...", "max_new_tokens": 8}` |
| `GET` | `/v1/requests/{id}` | 查询请求快照 |
| `POST` | `/v1/requests/{id}/step` | 推进单个请求一步并返回该步 logits |
| `POST` | `/v1/batches/step` | 按 `request_ids` 组成指定批次；省略时使用活跃队列和 `batch_size` |
| `POST` | `/v1/requests/{id}/release` | 离开服务并释放其页表引用 |
| `POST` | `/v1/maintenance/reclaim` | 清理空闲页并执行地址空间压缩 |

示例：

```bash
curl -sS http://127.0.0.1:8765/health
curl -sS -X POST http://127.0.0.1:8765/v1/requests \
  -H 'Content-Type: application/json' \
  -d '{"request_id":"demo","tokens":[1,2,3,4,5,6,7,8,9]}'
curl -sS -X POST http://127.0.0.1:8765/v1/batches/step \
  -H 'Content-Type: application/json' \
  -d '{"request_ids":["demo"]}'
curl -sS -X POST http://127.0.0.1:8765/v1/requests/demo/release
```

## 关键机制

**分页与引用计数。** 每个 `KVPage` 固定保存 `page_tokens × kv_heads × head_dim` 个 K 和 V 双精度值。请求的 `PageMapping(page_id, generation)` 构成逻辑页表；`PagePool` 用 `refcount` 和 owner 集合管理物理页。共享前缀只增加引用并复用同一个 `KVPage`，不会复制 KV 载荷。

**精确前缀命中。** 仅完整对齐的 token 块可进入 `PrefixRegistry`，键包含起始位置、token 元组和模型指纹。命中时校验页键、有效长度和引用状态；注册表还保存 K/V SHA-256 摘要用于完整性和压缩前后比对。第一个 token 不同的前缀块不会产生伪命中。

**批次不变性。** `service.step` 只改变调度顺序和批次成员。`compute_logits` 始终为单个请求沿逻辑位置升序执行 attention，softmax、加权求和、输出投影和 LM head 的浮点累加顺序固定；不同批次不会引入跨请求归约。验收在 `solo`、`pair`、`mixed`、`wide` 和同服务动态换组五种拓扑下比较完整 logits，当前机器结果为逐位一致。

**离开隔离。** `release` 删除请求并逐映射释放 owner。引用计数归零的私有页立即替换为全零 `array('d')`、清空键和摘要并进入空闲列表；再次分配时 generation 递增。内核只遍历 `page.valid_tokens`，因此页尾之外的物理槽位即使残留旧值也不会参与计算。测试会复用同一组物理页并与全新参考服务逐元素比较。

**碎片回收与整理。** 空闲页通过 LIFO 列表复用，避免请求进出导致页数量单调增长。`reclaim_fragments` 先擦除空闲页，再将存活页和空闲页重排为连续页 ID，并同步更新所有请求页表与前缀注册表。压缩不移动或复制 K/V 数组，只重映射 ID；测试验证 logits 最大差为 `0`、所有页摘要不变、存活页数不变。

**缓存容量口径。** 容量加速比使用同一组 16 个请求、32 token 共享前缀和 17–24 token 独立后缀：不复用方案需要 `112` 个私有页，共享方案只需要 `52` 个唯一物理页，比值为 `2.1538`。缓存峰值门限同时检查每次提交后的 `live_pages × page_bytes / 活跃序列真实 KV 字节`，该负载最大值为 `1.1429`。

**延迟口径。** 进程内基准使用 `page_tokens=16、kv_heads=4、head_dim=16、vocab_size=128`，24 个请求、24 轮、64 token 共享前缀和 16–39 token 独立后缀；批次大小按 `1/2/3/5/8/12/16/20/24/32` 循环并受活跃请求数限制，记录 241 个单请求内核样本和 24 个批步样本。HTTP 基准使用同一规模，额外包含 JSON 序列化、回环连接和请求处理开销。所有门限由代码实时判定，失败时验收进程返回非零退出码。

## 最新本机结果

以下数值来自 `python3 run_all_tests.py` 生成的 `artifacts/acceptance-report.json`，以及 `python3 benchmarks/http_latency.py` 生成的 `artifacts/http-latency-report.json`：

| 门限 | 要求 | 实测 |
| --- | --- | --- |
| 跨批次 logits 最大绝对偏差 | `< 1e-5` | `0.0` |
| 前缀命中 logits 最大偏差 | `< 1e-5` | `0.0` |
| 回收页后新请求 logits 偏差 | `< 1e-5` | `0.0` |
| 容量效率 | `>= 2.0x` | `2.1538x` |
| 瞬时缓存峰值/真实需求 | `<= 1.2` | `1.1429` |
| 进程内单请求 P95 | `< 120 ms` | `1.026 ms` |
| 进程内批步 P95（最大批次 24） | `< 120 ms` | `23.208 ms` |
| HTTP 批处理端到端 P95 | `< 120 ms` | `16.112 ms` |
| 正式测试 | 全部通过 | `16/16`，含 40 组随机页大小/批次/压缩属性用例 |

容器 CPU 负载会影响绝对毫秒数，但当前中等规模批步相对 `120 ms` 门限仍有约 5 倍余量，单请求内核和 HTTP 路径余量更大；容量和正确性门限不依赖计时波动。

## 目录

```text
paged_kv_service/
  config.py       # 页大小、模型维度、阈值和不可变配置
  model.py        # 确定性固定权重注意力模型与 K/V 表
  kernel.py       # 单请求有序 attention 与 logits 计算
  pages.py        # KVPage、PageMapping、PagePool、引用计数和压缩
  prefix.py       # 内容键前缀注册表与 LRU 驱逐
  service.py      # 动态提交、可变批次步进、释放、回收和统计
  server.py       # 标准库 ThreadingHTTPServer JSON API
  acceptance.py   # 正确性、容量、碎片和延迟验收门
  __main__.py     # python -m paged_kv_service 入口
tests/            # 16 个 unittest 回归测试（含随机属性测试）
benchmarks/       # 完整基准和 HTTP 端到端延迟脚本
examples/         # 可运行快速示例
run_all_tests.py  # 测试 + 验收报告一键入口
```

## 扩展到真实推理栈

保留 `PagePool`、`PrefixRegistry`、`SequenceState.page_table` 和 `BatchStepResult` 契约，将 `DeterministicAttentionModel` 替换为真实模型的 K/V 投影，并将 `compute_logits` 替换为 PagedAttention/FlashAttention 风格的分页内核。批处理内核仍应按请求固定逻辑顺序或使用经过误差验证的分块归约；若采用浮点累加重排，应复用 `tests/test_equivalence.py` 的跨批次比较并将最大绝对偏差控制在 `1e-5` 内。生产环境还可将 `server.py` 前面接入队列和多 worker，但服务层的锁、引用计数和释放边界已经覆盖动态进出语义。
