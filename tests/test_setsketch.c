#define _POSIX_C_SOURCE 199309L

#include "setsketch.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CHECK(cond)                                                        \
    do {                                                                   \
        if (!(cond)) {                                                     \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            exit(1);                                                       \
        }                                                                  \
    } while (0)

static uint64_t rng_state;
static uint64_t next_u64(void) {
    uint64_t z = (rng_state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static void gen_key(uint8_t *buf, uint64_t a, uint64_t b) {
    memcpy(buf, &a, 8);
    memcpy(buf + 8, &b, 8);
}

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

/* 签名必须一致 */
static void expect_same_signature(const sk_sketch *a, const sk_sketch *b) {
    size_t na = sk_signature(a, NULL, 0);
    size_t nb = sk_signature(b, NULL, 0);
    CHECK(na == nb);
    uint8_t *ba = malloc(na), *bb = malloc(nb);
    CHECK(sk_signature(a, ba, na) == na);
    CHECK(sk_signature(b, bb, nb) == nb);
    CHECK(memcmp(ba, bb, na) == 0);
    free(ba);
    free(bb);
}

#define KEYLEN 16
#define RATE 0.025
#define SEED 42ULL

/* 固定种子下，同一集合不同插入顺序 -> 相同摘要 */
static void test_determinism(void) {
    const size_t n = 200000;
    uint8_t(*keys)[KEYLEN] = malloc(n * KEYLEN);
    rng_state = 1;
    for (size_t i = 0; i < n; i++)
        gen_key(keys[i], next_u64(), next_u64());

    sk_sketch *a = sk_create(RATE, SEED);
    for (size_t i = 0; i < n; i++)
        sk_add(a, keys[i], KEYLEN);

    /* 打乱顺序（固定种子的 Fisher-Yates） */
    size_t *ord = malloc(n * sizeof(size_t));
    for (size_t i = 0; i < n; i++)
        ord[i] = i;
    rng_state = 7;
    for (size_t i = n - 1; i > 0; i--) {
        size_t j = (size_t)(next_u64() % (i + 1));
        size_t t = ord[i];
        ord[i] = ord[j];
        ord[j] = t;
    }
    sk_sketch *b = sk_create(RATE, SEED);
    for (size_t i = 0; i < n; i++)
        sk_add(b, keys[ord[i]], KEYLEN);

    expect_same_signature(a, b);
    CHECK(fabs(sk_cardinality(a) - sk_cardinality(b)) < 1e-9);

    sk_destroy(a);
    sk_destroy(b);
    free(keys);
    free(ord);
    printf("ok determinism\n");
}

/* 改变分片边界不影响合并后的摘要 */
static void test_shard_invariance(void) {
    const size_t n = 200000;
    uint8_t(*keys)[KEYLEN] = malloc(n * KEYLEN);
    rng_state = 2;
    for (size_t i = 0; i < n; i++)
        gen_key(keys[i], next_u64(), next_u64());

    sk_sketch *ref = sk_create(RATE, SEED);
    for (size_t i = 0; i < n; i++)
        sk_add(ref, keys[i], KEYLEN);

    const size_t shard_counts[] = {1, 2, 3, 7, 64, 1000};
    for (size_t s = 0; s < sizeof(shard_counts) / sizeof(shard_counts[0]); s++) {
        size_t ns = shard_counts[s];
        sk_sketch *merged = sk_create(RATE, SEED);
        for (size_t sh = 0; sh < ns; sh++) {
            sk_sketch *part = sk_create(RATE, SEED);
            /* 跨片拼接：按轮询切分，模拟任意分片边界 */
            for (size_t i = sh; i < n; i += ns)
                sk_add(part, keys[i], KEYLEN);
            CHECK(sk_merge_into(merged, part) == 0);
            sk_destroy(part);
        }
        expect_same_signature(ref, merged);
        sk_destroy(merged);
    }
    sk_destroy(ref);
    free(keys);
    printf("ok shard_invariance\n");
}

/* 重复元素不改变摘要与估计 */
static void test_duplicates(void) {
    const size_t n = 100000;
    rng_state = 3;
    sk_sketch *a = sk_create(RATE, SEED);
    sk_sketch *b = sk_create(RATE, SEED);
    for (size_t i = 0; i < n; i++) {
        uint8_t k[KEYLEN];
        gen_key(k, next_u64(), next_u64());
        sk_add(a, k, KEYLEN);
        for (int r = 0; r < 3; r++)
            sk_add(b, k, KEYLEN);
    }
    expect_same_signature(a, b);
    CHECK(fabs(sk_cardinality(a) - sk_cardinality(b)) < 1e-9);
    CHECK(sk_jaccard(a, b) == 1.0);
    sk_destroy(a);
    sk_destroy(b);
    printf("ok duplicates\n");
}

/* 删除与插入配对后，摘要等于直接构建的剩余集合 */
static void test_deletes(void) {
    const size_t n = 200000;
    uint8_t(*keys)[KEYLEN] = malloc(n * KEYLEN);
    rng_state = 4;
    for (size_t i = 0; i < n; i++)
        gen_key(keys[i], next_u64(), next_u64());

    sk_sketch *a = sk_create(RATE, SEED);
    for (size_t i = 0; i < n; i++)
        sk_add(a, keys[i], KEYLEN);
    /* 删除前 40% */
    for (size_t i = 0; i < n * 2 / 5; i++)
        sk_remove(a, keys[i], KEYLEN);

    sk_sketch *b = sk_create(RATE, SEED);
    for (size_t i = n * 2 / 5; i < n; i++)
        sk_add(b, keys[i], KEYLEN);

    expect_same_signature(a, b);
    CHECK(sk_jaccard(a, b) == 1.0);

    /* 全部删除 -> 空集 */
    for (size_t i = n * 2 / 5; i < n; i++)
        sk_remove(a, keys[i], KEYLEN);
    CHECK(sk_is_empty(a));
    CHECK(sk_cardinality(a) == 0.0);

    sk_destroy(a);
    sk_destroy(b);
    free(keys);
    printf("ok deletes\n");
}

/* 空集不能与单元素集混淆 */
static void test_empty_vs_singleton(void) {
    sk_sketch *empty = sk_create(RATE, SEED);
    sk_sketch *one = sk_create(RATE, SEED);
    sk_sketch *one2 = sk_create(RATE, SEED);
    sk_sketch *other = sk_create(RATE, SEED);
    uint8_t k[KEYLEN], k2[KEYLEN];
    gen_key(k, 123, 456);
    gen_key(k2, 789, 101112);
    sk_add(one, k, KEYLEN);
    sk_add(one2, k, KEYLEN);
    sk_add(other, k2, KEYLEN);

    CHECK(sk_is_empty(empty) == 1);
    CHECK(sk_is_empty(one) == 0);
    CHECK(sk_cardinality(empty) == 0.0);
    CHECK(sk_cardinality(one) >= 1.0);
    CHECK(sk_jaccard(empty, empty) == 1.0);
    CHECK(sk_jaccard(empty, one) == 0.0);
    CHECK(sk_jaccard(one, empty) == 0.0);
    CHECK(sk_jaccard(one, one2) == 1.0);
    CHECK(sk_jaccard(one, other) == 0.0);

    sk_destroy(empty);
    sk_destroy(one);
    sk_destroy(one2);
    sk_destroy(other);
    printf("ok empty_vs_singleton\n");
}

/* 精度：偏差超过 1%（绝对值 0.01）的估计比例必须低于 1% */
static void test_accuracy(void) {
    const size_t n = 1000000; /* 每个集合的唯一元素数 */
    const int trials = 150;
    const double js[] = {0.1, 0.5, 0.9};
    for (size_t t = 0; t < sizeof(js) / sizeof(js[0]); t++) {
        double jtrue = js[t];
        size_t shared = (size_t)(2.0 * n * jtrue / (1.0 + jtrue));
        size_t own = n - shared;
        int bad = 0;
        for (int trial = 0; trial < trials; trial++) {
            sk_sketch *a = sk_create(RATE, SEED);
            sk_sketch *b = sk_create(RATE, SEED);
            uint64_t base = (uint64_t)trial * 1000003ULL + 17;
            for (size_t i = 0; i < shared; i++) {
                uint8_t k[KEYLEN];
                gen_key(k, base ^ (i * 3 + 0), i * 0x9E37U + 1);
                sk_add(a, k, KEYLEN);
                sk_add(b, k, KEYLEN);
            }
            for (size_t i = 0; i < own; i++) {
                uint8_t ka[KEYLEN], kb[KEYLEN];
                gen_key(ka, base ^ (i * 3 + 1), i * 0x9E37U + 2);
                gen_key(kb, base ^ (i * 3 + 2), i * 0x9E37U + 3);
                sk_add(a, ka, KEYLEN);
                sk_add(b, kb, KEYLEN);
            }
            double est = sk_jaccard(a, b);
            if (fabs(est - jtrue) > 0.01)
                bad++;
            sk_destroy(a);
            sk_destroy(b);
        }
        printf("  J=%.1f: %d/%d 偏差>1%%\n", jtrue, bad, trials);
        CHECK(bad * 100 < trials); /* 低于 1% */
    }
    printf("ok accuracy\n");
}

/* 内存：摘要条目与字节数均低于真实唯一项的 3% */
static void test_memory(void) {
    const size_t n = 1000000;
    sk_sketch *sk = sk_create(RATE, SEED);
    rng_state = 5;
    for (size_t i = 0; i < n; i++) {
        uint8_t k[KEYLEN];
        gen_key(k, next_u64(), next_u64());
        sk_add(sk, k, KEYLEN);
    }
    size_t entries = sk_entries(sk);
    size_t bytes = sk_memory_bytes(sk);
    double raw = (double)n * KEYLEN;
    printf("  entries=%zu (%.2f%% of uniques), bytes=%zu (%.2f%% of raw)\n",
           entries, 100.0 * entries / n, bytes, 100.0 * bytes / raw);
    CHECK(entries < n * 3 / 100);
    CHECK((double)bytes < raw * 3 / 100);
    sk_destroy(sk);
    printf("ok memory\n");
}

/* 吞吐：至少 2 GB/s */
static void test_throughput(void) {
    const size_t n = 8000000;
    uint8_t(*keys)[KEYLEN] = malloc(n * KEYLEN);
    sk_sketch *sk = sk_create(RATE, SEED);
    rng_state = 6;
    for (size_t i = 0; i < n; i++) {
        gen_key(keys[i], next_u64(), next_u64());
    }
    double t0 = now_sec();
    for (size_t i = 0; i < n; i++)
        sk_add(sk, keys[i], KEYLEN);
    double dt = now_sec() - t0;
    double gbs = (double)n * KEYLEN / dt / 1e9;
    printf("  throughput: %.2f GB/s (%zu keys, %.2fs)\n", gbs, n, dt);
    CHECK(gbs >= 2.0);
    sk_destroy(sk);
    free(keys);
    printf("ok throughput\n");
}

int main(void) {
    test_determinism();
    test_shard_invariance();
    test_duplicates();
    test_deletes();
    test_empty_vs_singleton();
    test_accuracy();
    test_memory();
    test_throughput();
    printf("ALL TESTS PASSED\n");
    return 0;
}
