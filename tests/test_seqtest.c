#include "seqtest.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures = 0;

#define CHECK(cond, msg)                                              \
    do {                                                              \
        if (!(cond)) {                                                \
            printf("FAIL: %s:%d: %s\n", __FILE__, __LINE__, msg);     \
            failures++;                                               \
        }                                                             \
    } while (0)

/* ---- deterministic PRNG (xorshift64*) + Box-Muller ---- */

typedef struct { uint64_t st; } rng_t;

static void rng_seed(rng_t *r, uint64_t seed)
{
    r->st = seed ? seed : 0x9E3779B97F4A7C15ULL;
}

static uint64_t rng_next(rng_t *r)
{
    uint64_t x = r->st;
    x ^= x >> 12;
    x ^= x << 25;
    x ^= x >> 27;
    r->st = x;
    return x * 0x2545F4914F6CDD1DULL;
}

static double rng_uniform(rng_t *r) /* in (0,1) */
{
    return ((rng_next(r) >> 11) + 0.5) * (1.0 / 9007199254740992.0);
}

static double rng_gauss(rng_t *r)
{
    double u1 = rng_uniform(r);
    double u2 = rng_uniform(r);
    return sqrt(-2.0 * log(u1)) * cos(2.0 * 3.14159265358979323846 * u2);
}

/* standard Cauchy via tan */
static double rng_cauchy(rng_t *r)
{
    return tan(3.14159265358979323846 * (rng_uniform(r) - 0.5));
}

/* ---- scenarios ---- */

/* 明显改善 / 明显退化: average detection delay must be < 100 samples. */
static void test_shift(double zshift, int expect, const char *name)
{
    const int seeds = 16;
    double delay_sum = 0.0;
    for (int k = 0; k < seeds; k++) {
        st_tester t;
        CHECK(st_init(&t, 0.0, 1.0, 2.0, 0.01) == 0, "init");
        rng_t r;
        rng_seed(&r, 1000 + k);
        while (t.decision == ST_NONE && t.n < 100000)
            st_update(&t, zshift + rng_gauss(&r));
        if (t.decision != expect) {
            printf("FAIL: %s seed %d: decision=%d expected=%d\n",
                   name, k, t.decision, expect);
            failures++;
        }
        delay_sum += (double)t.decision_n;
    }
    double avg = delay_sum / seeds;
    printf("%-22s avg delay = %.1f samples\n", name, avg);
    CHECK(avg < 100.0, "average detection delay must be < 100 samples");
}

/* 无差异: null stream must never be flagged, even over long horizons. */
static void test_null(void)
{
    for (int k = 0; k < 4; k++) {
        st_tester t;
        st_init(&t, 0.0, 1.0, 2.0, 0.01);
        rng_t r;
        rng_seed(&r, 5000 + k);
        for (int i = 0; i < 1000000; i++)
            st_update(&t, rng_gauss(&r));
        if (t.decision != ST_NONE) {
            printf("FAIL: null seed %d flagged at n=%llu dir=%d\n",
                   k, (unsigned long long)t.decision_n, t.decision);
            failures++;
        }
    }
}

/* 无差异 + 重尾: Cauchy null (clipped scores stay bounded) -> no alarm. */
static void test_null_heavy_tail(void)
{
    st_tester t;
    st_init(&t, 0.0, 1.0, 2.0, 0.01);
    rng_t r;
    rng_seed(&r, 7777);
    for (int i = 0; i < 1000000; i++)
        st_update(&t, rng_cauchy(&r));
    CHECK(t.decision == ST_NONE, "heavy-tail null must not be flagged");
}

/* 重置: post-reset state and decisions must equal a fresh instance. */
static void test_reset(void)
{
    st_tester a, b;
    st_init(&a, 0.0, 1.0, 2.0, 0.01);
    st_init(&b, 0.0, 1.0, 2.0, 0.01);

    rng_t r;
    rng_seed(&r, 42);
    double stream[5000];
    for (int i = 0; i < 5000; i++)
        stream[i] = 1.0 + rng_gauss(&r);

    st_update_batch(&a, stream, 5000);
    CHECK(a.decision == ST_IMPROVEMENT, "pre-reset stream should alarm");

    st_reset(&a);
    CHECK(a.s == 0.0 && a.n == 0 && a.missing == 0 &&
          a.decision == ST_NONE && a.decision_n == 0,
          "reset must zero all accumulated state");

    st_update_batch(&a, stream, 5000);
    st_update_batch(&b, stream, 5000);
    CHECK(memcmp(&a, &b, sizeof(a)) == 0,
          "post-reset state must be bit-identical to a fresh tester");
}

/* 缺失观测: NaN / st_miss must not perturb the evidence at all. */
static void test_missing(void)
{
    st_tester clean, gappy;
    st_init(&clean, 0.0, 1.0, 2.0, 0.01);
    st_init(&gappy, 0.0, 1.0, 2.0, 0.01);

    rng_t r;
    rng_seed(&r, 99);
    uint64_t expected_missing = 0;
    for (int i = 0; i < 20000; i++) {
        double x = rng_gauss(&r);
        st_update(&clean, x);
        st_update(&gappy, x);
        if (i % 3 == 0) {
            st_update(&gappy, NAN);
            expected_missing++;
        }
        if (i % 7 == 0) {
            st_miss(&gappy);
            expected_missing++;
        }
    }
    CHECK(gappy.s == clean.s && gappy.n == clean.n,
          "missing observations must not change accumulated evidence");
    CHECK(gappy.missing == expected_missing, "missing count mismatch");
    CHECK(gappy.decision == clean.decision &&
          gappy.decision_n == clean.decision_n,
          "missing observations must not change the decision");
}

/* 分块方式不能改变已有证据: chunk sizes 1 / 7 / 1024 / all-at-once. */
static void test_chunk_invariance(void)
{
    enum { N = 100000 };
    double *data = malloc(sizeof(double) * N);
    rng_t r;
    rng_seed(&r, 1234);
    for (int i = 0; i < N; i++)
        data[i] = (i % 11 == 0) ? NAN : 0.3 + rng_gauss(&r);

    const size_t chunks[] = {1, 7, 1024, N};
    st_tester ref;
    st_init(&ref, 0.0, 1.0, 2.0, 0.01);
    int first = 1;
    for (int c = 0; c < 4; c++) {
        st_tester t;
        st_init(&t, 0.0, 1.0, 2.0, 0.01);
        size_t pos = 0;
        while (pos < N) {
            size_t k = chunks[c];
            if (pos + k > N) k = N - pos;
            st_update_batch(&t, data + pos, k);
            pos += k;
        }
        if (first) {
            ref = t;
            first = 0;
        } else {
            CHECK(memcmp(&ref, &t, sizeof(t)) == 0,
                  "chunk size must not change accumulated evidence");
        }
    }
    CHECK(ref.decision == ST_IMPROVEMENT, "drift stream should alarm");
    free(data);
}

/* 极端观测: outliers must not flip the alarm direction. */
static void test_extreme_observations(void)
{
    /* a handful of huge spikes in a null stream -> no false alarm */
    st_tester t;
    st_init(&t, 0.0, 1.0, 2.0, 0.01);
    rng_t r;
    rng_seed(&r, 31415);
    for (int i = 0; i < 200000; i++) {
        double x = rng_gauss(&r);
        if (i == 100 || i == 50000 || i == 150000) x = 1e9;
        if (i == 200 || i == 75000) x = -1e9;
        st_update(&t, x);
    }
    CHECK(t.decision == ST_NONE, "sparse outliers must not cause an alarm");

    /* degradation stream with periodic huge POSITIVE spikes:
     * the alarm direction must stay DEGRADATION, never flip. */
    st_tester d;
    st_init(&d, 0.0, 1.0, 2.0, 0.01);
    rng_seed(&r, 2718);
    while (d.decision == ST_NONE && d.n < 100000) {
        double x = -1.0 + rng_gauss(&r);
        if (d.n % 25 == 0) x = 1e9;
        st_update(&d, x);
    }
    CHECK(d.decision == ST_DEGRADATION,
          "extreme outliers must not flip the alarm direction");
}

/* 可复现性: identical streams give identical decisions and decision points. */
static void test_reproducibility(void)
{
    st_tester a, b;
    st_init(&a, 0.0, 1.0, 2.0, 0.01);
    st_init(&b, 0.0, 1.0, 2.0, 0.01);
    rng_t ra, rb;
    rng_seed(&ra, 2026);
    rng_seed(&rb, 2026);
    for (int i = 0; i < 50000; i++) {
        st_update(&a, -0.8 + rng_gauss(&ra));
        st_update(&b, -0.8 + rng_gauss(&rb));
    }
    CHECK(memcmp(&a, &b, sizeof(a)) == 0,
          "same input must reproduce identical state");
    CHECK(a.decision == ST_DEGRADATION && a.decision_n > 0,
          "degradation stream should be flagged");
}

/* 长流: 5M-sample null stream, plus memory budget check. */
static void test_long_stream_and_memory(void)
{
    printf("sizeof(st_tester)   = %zu bytes (budget 8192)\n",
           sizeof(st_tester));
    CHECK(sizeof(st_tester) < 8192, "memory footprint must be < 8 KB");

    st_tester t;
    st_init(&t, 0.0, 1.0, 2.0, 0.01);
    rng_t r;
    rng_seed(&r, 606060);
    for (long i = 0; i < 5000000L; i++)
        st_update(&t, rng_gauss(&r));
    CHECK(t.decision == ST_NONE, "5M-sample null stream must stay undecided");
    CHECK(t.n == 5000000L, "long stream counter mismatch");
}

int main(void)
{
    test_shift(+1.0, ST_IMPROVEMENT, "clear improvement");
    test_shift(-1.0, ST_DEGRADATION, "clear degradation");
    test_null();
    test_null_heavy_tail();
    test_reset();
    test_missing();
    test_chunk_invariance();
    test_extreme_observations();
    test_reproducibility();
    test_long_stream_and_memory();

    if (failures == 0) {
        printf("ALL TESTS PASSED\n");
        return 0;
    }
    printf("%d FAILURE(S)\n", failures);
    return 1;
}
