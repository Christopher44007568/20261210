#include "setsketch.h"

#include <stdlib.h>
#include <string.h>

/* ---------- 快速哈希（mum 风格，128 位乘法混合） ---------- */

static inline uint64_t sk_mum(uint64_t a, uint64_t b) {
    __uint128_t r = (__uint128_t)a * (__uint128_t)b;
    return (uint64_t)r ^ (uint64_t)(r >> 64);
}

#define SK_C0 0x9E3779B97F4A7C15ULL
#define SK_C1 0x9FB21C651E98DF25ULL
#define SK_C2 0xC2B2AE3D27D4EB4FULL

static uint64_t sk_hash(const void *data, size_t len, uint64_t seed) {
    const uint8_t *p = (const uint8_t *)data;
    if (len <= 16) {
        /* 短 key 快路径：一次或两次 8 字节读取（允许重叠），两次混合 */
        uint64_t x = 0, y = 0;
        if (len >= 8) {
            memcpy(&x, p, 8);
            memcpy(&y, p + len - 8, 8);
        } else if (len) {
            memcpy(&x, p, len);
        }
        return sk_mum(seed ^ SK_C0 ^ x,
                      sk_mum(y ^ (uint64_t)len * SK_C1, SK_C2));
    }
    uint64_t a = seed ^ SK_C0;
    uint64_t b = (uint64_t)len * SK_C1;
    while (len >= 16) {
        uint64_t x, y;
        memcpy(&x, p, 8);
        memcpy(&y, p + 8, 8);
        a = sk_mum(a ^ x, SK_C1);
        b = sk_mum(b ^ y, SK_C2);
        p += 16;
        len -= 16;
    }
    if (len >= 8) {
        uint64_t x;
        memcpy(&x, p, 8);
        a = sk_mum(a ^ x, SK_C1);
        p += 8;
        len -= 8;
    }
    if (len) {
        uint64_t t = 0;
        memcpy(&t, p, len);
        b = sk_mum(b ^ t, SK_C2);
    }
    return sk_mum(a ^ b, SK_C0);
}

/* ---------- 摘要结构 ---------- */

struct sk_sketch {
    uint64_t seed;
    double rate;        /* 采样率 p */
    uint64_t theta;     /* 采样阈值：hash < theta 进入摘要 */
    uint64_t sum_lo;    /* 全量哈希和（低 64 位），用于空集判定 */
    uint64_t sum_hi;    /* 全量哈希和（高 64 位） */
    size_t count;       /* 表中条目数 */
    size_t mask;        /* 容量 - 1（容量为 2 的幂） */
    uint64_t *keys;     /* 采样哈希值，0 表示空槽 */
    uint32_t *counts;   /* 对应元素出现次数（多重集合语义） */
};

#define SK_MIN_CAP 16u
#define SK_LOAD_NUM 4u /* 负载因子 4/5 */
#define SK_LOAD_DEN 5u

sk_sketch *sk_create(double sampling_rate, uint64_t seed) {
    if (sampling_rate <= 0.0 || sampling_rate > 1.0)
        return NULL;
    sk_sketch *sk = (sk_sketch *)calloc(1, sizeof(*sk));
    if (!sk)
        return NULL;
    sk->seed = seed;
    sk->rate = sampling_rate;
    sk->theta = sampling_rate >= 1.0
                    ? UINT64_MAX
                    : (uint64_t)(sampling_rate * 18446744073709551616.0L);
    sk->mask = SK_MIN_CAP - 1;
    sk->keys = (uint64_t *)calloc(SK_MIN_CAP, sizeof(uint64_t));
    sk->counts = (uint32_t *)calloc(SK_MIN_CAP, sizeof(uint32_t));
    if (!sk->keys || !sk->counts) {
        sk_destroy(sk);
        return NULL;
    }
    return sk;
}

void sk_destroy(sk_sketch *sk) {
    if (!sk)
        return;
    free(sk->keys);
    free(sk->counts);
    free(sk);
}

static void sk_table_insert(sk_sketch *sk, uint64_t key, uint32_t delta) {
    size_t i = (size_t)key & sk->mask;
    while (sk->keys[i] != 0) {
        if (sk->keys[i] == key) {
            sk->counts[i] += delta;
            return;
        }
        i = (i + 1) & sk->mask;
    }
    sk->keys[i] = key;
    sk->counts[i] = delta;
    sk->count++;
}

static int sk_grow(sk_sketch *sk) {
    size_t new_cap = (sk->mask + 1) << 1;
    uint64_t *old_keys = sk->keys;
    uint32_t *old_counts = sk->counts;
    size_t old_cap = sk->mask + 1;
    sk->keys = (uint64_t *)calloc(new_cap, sizeof(uint64_t));
    sk->counts = (uint32_t *)calloc(new_cap, sizeof(uint32_t));
    if (!sk->keys || !sk->counts) {
        free(sk->keys);
        free(sk->counts);
        sk->keys = old_keys;
        sk->counts = old_counts;
        return -1;
    }
    sk->mask = new_cap - 1;
    sk->count = 0;
    for (size_t i = 0; i < old_cap; i++) {
        if (old_keys[i] != 0)
            sk_table_insert(sk, old_keys[i], old_counts[i]);
    }
    free(old_keys);
    free(old_counts);
    return 0;
}

static void sk_accum_add(sk_sketch *sk, uint64_t h) {
    uint64_t lo = sk->sum_lo;
    sk->sum_lo += h;
    if (sk->sum_lo < lo)
        sk->sum_hi++;
}

static void sk_accum_sub(sk_sketch *sk, uint64_t h) {
    uint64_t lo = sk->sum_lo;
    sk->sum_lo -= h;
    if (sk->sum_lo > lo)
        sk->sum_hi--;
}

void sk_add(sk_sketch *sk, const void *key, size_t len) {
    uint64_t h = sk_hash(key, len, sk->seed);
    sk_accum_add(sk, h);
    if (h >= sk->theta)
        return;
    if (h == 0)
        h = 1; /* 0 保留为空槽标记，概率 2^-64，可忽略 */
    if ((sk->count + 1) * SK_LOAD_DEN > (sk->mask + 1) * SK_LOAD_NUM) {
        if (sk_grow(sk) != 0)
            return;
    }
    sk_table_insert(sk, h, 1);
}

void sk_add_many(sk_sketch *sk, const void *keys, size_t keylen, size_t count) {
    const uint8_t *p = (const uint8_t *)keys;
    for (size_t i = 0; i < count; i++, p += keylen)
        sk_add(sk, p, keylen);
}

void sk_remove(sk_sketch *sk, const void *key, size_t len) {
    uint64_t h = sk_hash(key, len, sk->seed);
    sk_accum_sub(sk, h);
    if (h >= sk->theta)
        return;
    if (h == 0)
        h = 1;
    size_t i = (size_t)h & sk->mask;
    while (sk->keys[i] != 0) {
        if (sk->keys[i] == h) {
            if (sk->counts[i] > 1) {
                sk->counts[i]--;
            } else {
                /* 删除槽位并回移后续探测链 */
                size_t k = i; /* 待填充的空槽 */
                size_t j = i;
                for (;;) {
                    j = (j + 1) & sk->mask;
                    if (sk->keys[j] == 0)
                        break;
                    size_t home = (size_t)sk->keys[j] & sk->mask;
                    int movable = (k < j) ? (home <= k || home > j)
                                          : (home <= k && home > j);
                    if (movable) {
                        sk->keys[k] = sk->keys[j];
                        sk->counts[k] = sk->counts[j];
                        k = j;
                    }
                }
                sk->keys[k] = 0;
                sk->counts[k] = 0;
                sk->count--;
            }
            return;
        }
        i = (i + 1) & sk->mask;
    }
    /* 未找到：删除与插入未配对，忽略 */
}

int sk_merge_into(sk_sketch *dst, const sk_sketch *src) {
    if (dst->seed != src->seed || dst->rate != src->rate)
        return -1;
    sk_accum_add(dst, src->sum_lo);
    /* 高 64 位直接相加（进位丢弃不影响 2^-128 级别的判定） */
    dst->sum_hi += src->sum_hi;
    for (size_t i = 0; i <= src->mask; i++) {
        uint64_t k = src->keys[i];
        if (k == 0)
            continue;
        if ((dst->count + 1) * SK_LOAD_DEN > (dst->mask + 1) * SK_LOAD_NUM) {
            if (sk_grow(dst) != 0)
                return -1;
        }
        sk_table_insert(dst, k, src->counts[i]);
    }
    return 0;
}

double sk_jaccard(const sk_sketch *a, const sk_sketch *b) {
    int ea = sk_is_empty(a);
    int eb = sk_is_empty(b);
    if (ea && eb)
        return 1.0;
    if (ea || eb)
        return 0.0;
    size_t inter = 0, uni = 0;
    /* 遍历较小的表，在较大的表中探测 */
    const sk_sketch *small = a, *large = b;
    if (a->count > b->count) {
        small = b;
        large = a;
    }
    for (size_t i = 0; i <= small->mask; i++) {
        uint64_t k = small->keys[i];
        if (k == 0)
            continue;
        uni++;
        size_t j = (size_t)k & large->mask;
        while (large->keys[j] != 0) {
            if (large->keys[j] == k) {
                inter++;
                break;
            }
            j = (j + 1) & large->mask;
        }
    }
    uni += large->count - inter;
    if (uni == 0) {
        /* 两边都非空但并集无采样（极小集合）：
         * 哈希和相等则视为同一集合，否则视为不相交。 */
        return (a->sum_lo == b->sum_lo && a->sum_hi == b->sum_hi) ? 1.0 : 0.0;
    }
    return (double)inter / (double)uni;
}

double sk_cardinality(const sk_sketch *sk) {
    if (sk_is_empty(sk))
        return 0.0;
    double est = (double)sk->count / sk->rate;
    return est < 1.0 ? 1.0 : est;
}

int sk_is_empty(const sk_sketch *sk) {
    return sk->count == 0 && sk->sum_lo == 0 && sk->sum_hi == 0;
}

size_t sk_memory_bytes(const sk_sketch *sk) {
    size_t cap = sk->mask + 1;
    return sizeof(*sk) + cap * (sizeof(uint64_t) + sizeof(uint32_t));
}

size_t sk_entries(const sk_sketch *sk) {
    return sk->count;
}

static int cmp_u64(const void *pa, const void *pb) {
    uint64_t a = *(const uint64_t *)pa;
    uint64_t b = *(const uint64_t *)pb;
    return (a > b) - (a < b);
}

size_t sk_signature(const sk_sketch *sk, void *buf, size_t cap) {
    /* 签名只包含估计相关状态：seed、采样率、采样哈希的存在性集合。
     * 不包含多重性计数与空集判定累加器，因此对重复元素不变。 */
    size_t need = sizeof(uint64_t) + sizeof(double) + sizeof(uint64_t) +
                  sk->count * sizeof(uint64_t);
    if (!buf || cap < need)
        return need;
    uint8_t *out = (uint8_t *)buf;
    memcpy(out, &sk->seed, 8);
    out += 8;
    memcpy(out, &sk->rate, sizeof(double));
    out += sizeof(double);
    uint64_t n = sk->count;
    memcpy(out, &n, 8);
    out += 8;
    uint64_t *sorted = (uint64_t *)out;
    size_t w = 0;
    for (size_t i = 0; i <= sk->mask; i++) {
        if (sk->keys[i] != 0)
            sorted[w++] = sk->keys[i];
    }
    qsort(sorted, w, sizeof(uint64_t), cmp_u64);
    return need;
}
