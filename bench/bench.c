#define _POSIX_C_SOURCE 199309L

#include "setsketch.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint64_t rng_state = 99;
static uint64_t next_u64(void) {
    uint64_t z = (rng_state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static void bench_throughput(size_t keylen, double rate) {
    size_t n = (size_t)(512.0 * 1024 * 1024 / keylen); /* 512 MB */
    uint8_t *keys = malloc(n * keylen);
    for (size_t i = 0; i < n * keylen; i += 8) {
        uint64_t v = next_u64();
        memcpy(keys + i, &v, 8);
    }
    sk_sketch *sk = sk_create(rate, 42);
    double t0 = now_sec();
    sk_add_many(sk, keys, keylen, n);
    double dt = now_sec() - t0;
    double gbs = (double)n * keylen / dt / 1e9;
    printf("throughput keylen=%3zu p=%.3f: %6.2f GB/s (%zu keys, %.2fs) %s\n",
           keylen, rate, gbs, n, dt, gbs >= 2.0 ? "PASS" : "FAIL");
    sk_destroy(sk);
    free(keys);
}

static void bench_memory(size_t n, size_t keylen, double rate) {
    sk_sketch *sk = sk_create(rate, 42);
    uint8_t *k = malloc(keylen);
    for (size_t i = 0; i < n; i++) {
        for (size_t j = 0; j < keylen; j += 8) {
            uint64_t v = next_u64();
            memcpy(k + j, &v, 8);
        }
        sk_add(sk, k, keylen);
    }
    size_t bytes = sk_memory_bytes(sk);
    double raw = (double)n * keylen;
    printf("memory n=%zu keylen=%zu p=%.3f: entries=%zu (%.2f%%) bytes=%zu (%.2f%% of raw) %s\n",
           n, keylen, rate, sk_entries(sk), 100.0 * sk_entries(sk) / n, bytes,
           100.0 * bytes / raw,
           (sk_entries(sk) < n * 3 / 100 && (double)bytes < raw * 3 / 100)
               ? "PASS"
               : "FAIL");
    sk_destroy(sk);
    free(k);
}

int main(void) {
    bench_throughput(16, 0.025);
    bench_throughput(32, 0.025);
    bench_throughput(64, 0.025);
    bench_throughput(16, 0.01);
    bench_memory(1000000, 16, 0.025);
    bench_memory(1000000, 16, 0.01);
    return 0;
}
