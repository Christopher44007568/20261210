# setsketch — 可合并、支持删除的集合相似度摘要组件

对大规模集合流式构建有界摘要，快速估计两个集合的 Jaccard 相似度与唯一基数。
纯 C11 实现，零依赖。

## 设计

每个元素经种子化哈希（mum 风格 128 位乘法混合）映射到 64 位哈希值，
摘要由两部分组成：

1. **阈值采样表**：所有满足 `hash < theta = p · 2^64` 的元素哈希（开放寻址
   哈希表，附带多重性计数）。采样成员资格只取决于元素自身哈希与固定阈值，
   与其他元素无关。
2. **128 位哈希和累加器**：全量元素哈希之和（含多重性），用于空集判定。

因为两部分状态都是**当前多重集合与种子的纯函数**，组件天然满足：

| 需求 | 机制 |
| --- | --- |
| 固定种子复跑一致 | 无任何随机源、时间源；哈希仅由 key 与 seed 决定 |
| 分片边界无关 | 合并 = 采样表求并 + 累加器求和，满足交换律/结合律 |
| 重复元素 | 估计基于存在性；重复插入不改变估计与规范签名 |
| 删除 | 与插入配对（多重集合语义），计数归零即精确移除 |
| 空集 ≠ 单元素集 | 哈希和累加器：空集精确为 0，非空以 1 − 2⁻¹²⁸ 非零 |
| 内存 < 唯一项 3% | 采样率 p = 2.5%（默认），条目数 ≈ p·N，字节数 ≈ 2.5%·原始 |
| 吞吐 ≥ 2 GB/s | mum 哈希 + 批量接口，实测 16B key 约 3 GB/s，64B 约 8.5 GB/s |
| 偏差 >1% 的比例 < 1% | p·‖A∪B‖ 个样本上的超几何估计，详见下文调优 |

## 精度与调优

Jaccard 估计标准差约为 `sqrt(J(1-J) / (p · |A∪B|))`。默认 p = 0.025、
并集 130 万元素时标准差 ≈ 0.28%，偏差超过 1%（绝对值）的概率 ≈ 2×10⁻⁴。

**可用更大抽样量换准确率**：创建时调高 `sampling_rate`（内存线性增长），
或调低以省内存。给定目标：`p ≥ (z·σ_target⁻¹)² · J(1-J) / |A∪B|`，
其中 z 取 3~4 对应失效率 0.3%~0.01%。

## 语义约定

- 删除必须与先前的插入配对（多重集合语义）。未配对的删除不影响采样表，
  但会使空集判定累加器失真。
- 两空集相似度定义为 1.0；一空一非空为 0.0。
- 合并要求两个摘要的 `seed` 与 `sampling_rate` 相同，否则返回错误。

## 构建与验证

```sh
make test   # 需求回归：确定性/分片/重复/删除/空集/精度/内存/吞吐
make bench  # 吞吐与内存基准
```

## API 摘要

```c
sk_sketch *sk_create(double sampling_rate, uint64_t seed);
void     sk_add(sk_sketch *, const void *key, size_t len);
void     sk_add_many(sk_sketch *, const void *keys, size_t keylen, size_t n);
void     sk_remove(sk_sketch *, const void *key, size_t len);
int      sk_merge_into(sk_sketch *dst, const sk_sketch *src);
double   sk_jaccard(const sk_sketch *, const sk_sketch *);
double   sk_cardinality(const sk_sketch *);
int      sk_is_empty(const sk_sketch *);
size_t   sk_memory_bytes(const sk_sketch *);
size_t   sk_signature(const sk_sketch *, void *buf, size_t cap); /* 规范签名 */
```

`sk_signature` 导出与插入顺序、分片方式、重复次数无关的规范字节序列，
可用于跨复跑/跨分片的一致性校验（`memcmp` 比较即可）。

## 文件

- `include/setsketch.h` — 公共 API
- `src/setsketch.c` — 实现（哈希、采样表、合并、估计）
- `tests/test_setsketch.c` — 需求回归测试
- `bench/bench.c` — 吞吐/内存基准
