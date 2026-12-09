/*
 * setsketch: 可合并、支持删除的集合相似度摘要组件
 *
 * 设计：固定采样率 p 的阈值采样（hash < theta 的元素进入摘要），
 * 配合 128 位哈希和累加器做空集判定。摘要状态是当前多重集合与
 * 种子的纯函数，因此：
 *   - 固定种子下同一集合必然得到相同摘要（复跑一致）；
 *   - 分片边界、插入顺序不影响合并结果；
 *   - 删除与插入按多重集合语义配对，精确抵消；
 *   - 重复元素不改变估计（估计基于存在性而非计数）。
 */
#ifndef SETSKETCH_H
#define SETSKETCH_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct sk_sketch sk_sketch;

/* 创建摘要。sampling_rate ∈ (0,1]，seed 固定则结果可复现。
 * sampling_rate 越大越准、越占内存；估计标准差约为
 * sqrt(J(1-J) / (p * |A∪B|))。 */
sk_sketch *sk_create(double sampling_rate, uint64_t seed);
void sk_destroy(sk_sketch *sk);

/* 插入 / 删除一个元素。删除需与先前的插入配对（多重集合语义）；
 * 未配对的删除不影响采样表，但会破坏空集判定累加器。 */
void sk_add(sk_sketch *sk, const void *key, size_t len);
void sk_remove(sk_sketch *sk, const void *key, size_t len);

/* 批量插入：keys 为 count 个连续存放、各 keylen 字节的元素。
 * 在组件内部完成哈希循环，吞吐高于逐次调用 sk_add。 */
void sk_add_many(sk_sketch *sk, const void *keys, size_t keylen, size_t count);

/* 合并两个摘要（要求 seed 与 sampling_rate 相同），结果写入 dst。
 * 合并满足交换律与结合律，与分片方式无关。成功返回 0，参数不兼容返回 -1。 */
int sk_merge_into(sk_sketch *dst, const sk_sketch *src);

/* Jaccard 相似度估计 ∈ [0,1]。两空集定义为 1.0，一空一非空为 0.0。 */
double sk_jaccard(const sk_sketch *a, const sk_sketch *b);

/* 唯一元素数估计。空集精确为 0，非空集至少为 1。 */
double sk_cardinality(const sk_sketch *sk);

/* 空集判定：空集精确返回 1；非空集以 1 - 2^-128 的概率返回 0。 */
int sk_is_empty(const sk_sketch *sk);

/* 当前摘要占用的堆内存字节数。 */
size_t sk_memory_bytes(const sk_sketch *sk);

/* 当前摘要中的采样条目数。 */
size_t sk_entries(const sk_sketch *sk);

/* 导出规范签名：状态确定则字节序列确定，与插入顺序、分片、
 * 重复次数无关（基于存在性）。用于跨复跑/跨分片的一致性校验。
 * 返回写入字节数；buf 为 NULL 时仅返回所需长度。 */
size_t sk_signature(const sk_sketch *sk, void *buf, size_t cap);

#ifdef __cplusplus
}
#endif

#endif
