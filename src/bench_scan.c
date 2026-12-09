/*
 * Throughput / memory benchmark for multiscan.
 *
 * Profiles (deterministic, seeded):
 *   binary  (default gate) — 120k two-byte high-byte signatures scanned over
 *            a 256 MiB ASCII text buffer with sparse embedded markers. The
 *            hot path is the raw 65536-entry direct prefix table; this is
 *            the cache-friendly short-signature / binary-boundary regime.
 *   keyword — 100k long (10..40 B) mixed-case keywords over a 256 MiB
 *            lowercase text corpus with sparse embeds; exercises the
 *            Bloom-gated compact signature chain for long patterns.
 *   dense   — adversarial small-alphabet short patterns with dense anchors
 *            and many accidental matches (characterization only).
 *
 * Every profile places one marker ending exactly on the last input byte and
 * the benchmark asserts the scanner reports it (tail-segment coverage).
 * Timing wraps the full public ms_scan() call (filter + verification +
 * canonical sort). The memory contract is enforced separately by
 * bench/memory_check.py on long-keyword workloads.
 */
#include "multiscan.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint64_t rng_state = 0x9e3779b97f4a7c15ULL;

static uint64_t xrnd(void) {
    uint64_t x = rng_state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    rng_state = x;
    return x;
}

static double now_seconds(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static const char ALPHA36[] = "abcdefghijklmnopqrstuvwxyz0123456789";
static const char ALPHA64[] =
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.";
static const char TEXT27[] = "abcdefghijklmnopqrstuvwxyz ";
static const char CORPUS32[] = "abcdefghijklmnopqrstuvwxyz 01234";

typedef struct {
    uint8_t *pblob;
    uint32_t *poff;
    ms_pattern *pats;
    size_t n;
} PatternSet;

/* profile: 0=binary(2B high), 1=keyword(long rich), 2=dense(4..24 alpha36) */
static int build_patterns(size_t n, int profile, uint64_t seed,
                          PatternSet *ps) {
    rng_state = seed ? seed : 1;
    memset(ps, 0, sizeof(*ps));
    ps->n = n;
    ps->poff = calloc(n + 1, sizeof(uint32_t));
    ps->pats = calloc(n, sizeof(ms_pattern));
    ps->pblob = malloc(n * 48 + 1);
    if (!ps->poff || !ps->pats || !ps->pblob) return -1;

    size_t total = 0;
    for (size_t i = 0; i < n; ++i) {
        uint32_t len;
        const char *alpha;
        uint32_t alpha_len;
        if (profile == 0) {
            len = 2;
        } else if (profile == 1) {
            len = 10 + (uint32_t)(xrnd() % 31); /* 10..40 */
            alpha = ALPHA64;
            alpha_len = (uint32_t)sizeof(ALPHA64) - 1;
        } else {
            len = 4 + (uint32_t)(xrnd() % 21); /* 4..24 */
            alpha = ALPHA36;
            alpha_len = 36;
        }
        for (uint32_t k = 0; k < len; ++k) {
            uint8_t c;
            if (profile == 0) {
                c = (uint8_t)(0x80u + (xrnd() % 128)); /* high bytes */
            } else {
                c = (uint8_t)alpha[xrnd() % alpha_len];
            }
            ps->pblob[total + k] = c;
        }
        ps->poff[i] = (uint32_t)total;
        ps->pats[i].data = ps->pblob + total;
        ps->pats[i].len = len;
        ps->pats[i].case_mode = MS_CASE_SENSITIVE;
        total += len;
    }
    /* Force the final pattern to a known tail marker. */
    if (profile == 0) {
        ps->pblob[total - 2] = 0x80;
        ps->pblob[total - 1] = 0xff;
    } else {
        /* keep its generated content; it is copied verbatim at the tail */
    }
    ps->poff[n] = (uint32_t)total;
    return 0;
}

static uint8_t *build_corpus(size_t bytes, const PatternSet *ps, int profile,
                             size_t embed_count, uint32_t *tail_pid_out,
                             uint32_t *tail_start_out) {
    uint8_t *buf = malloc(bytes ? bytes : 1);
    if (!buf) return NULL;
    const char *filler = (profile == 2) ? CORPUS32 : TEXT27;
    uint32_t filler_len = (uint32_t)strlen(filler);
    for (size_t i = 0; i < bytes; ++i)
        buf[i] = (uint8_t)filler[xrnd() % filler_len];

    for (size_t e = 0; e < embed_count; ++e) {
        uint32_t pid = (uint32_t)(xrnd() % ps->n);
        uint32_t begin = ps->poff[pid];
        uint32_t plen = ps->poff[pid + 1] - begin;
        if ((size_t)plen > bytes) continue;
        size_t pos = xrnd() % (bytes - plen + 1);
        memcpy(buf + pos, ps->pblob + begin, plen);
    }

    uint32_t tail_pid = (uint32_t)(ps->n - 1);
    uint32_t begin = ps->poff[tail_pid];
    uint32_t plen = ps->poff[tail_pid + 1] - begin;
    size_t tail_start = bytes - plen;
    memcpy(buf + tail_start, ps->pblob + begin, plen);
    *tail_pid_out = tail_pid;
    *tail_start_out = (uint32_t)tail_start;
    return buf;
}

static int cmp_double(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static void write_json(const char *path, const char *profile_name, size_t npat,
                       size_t pbytes, size_t ibytes, size_t input_bytes,
                       size_t hits, int tail_ok, const double *gbps,
                       int iters, double median, double best,
                       double min_gbps, int gate_ok) {
    FILE *f = path ? fopen(path, "w") : stdout;
    if (!f) {
        fprintf(stderr, "bench: cannot write %s: %s\n", path, strerror(errno));
        return;
    }
    fprintf(f,
            "{\n"
            "  \"profile\": \"%s\",\n"
            "  \"patterns\": %zu,\n"
            "  \"pattern_text_bytes\": %zu,\n"
            "  \"index_bytes\": %zu,\n"
            "  \"index_ratio\": %.4f,\n"
            "  \"input_bytes\": %zu,\n"
            "  \"hits\": %zu,\n"
            "  \"tail_marker_ok\": %s,\n"
            "  \"iters_gbps\": [",
            profile_name, npat, pbytes, ibytes,
            pbytes ? (double)ibytes / (double)pbytes : 0.0,
            input_bytes, hits, tail_ok ? "true" : "false");
    for (int i = 0; i < iters; ++i)
        fprintf(f, "%s%.3f", i ? ", " : "", gbps[i]);
    fprintf(f,
            "],\n"
            "  \"median_gbps\": %.3f,\n"
            "  \"best_gbps\": %.3f,\n"
            "  \"min_required_gbps\": %.1f,\n"
            "  \"speed_gate_ok\": %s,\n"
            "  \"gate_ok\": %s\n"
            "}\n",
            median, best, min_gbps,
            median >= min_gbps ? "true" : "false",
            gate_ok ? "true" : "false");
    if (path) fclose(f);
}

int main(int argc, char **argv) {
    size_t npat = 120000;
    size_t mb = 256;
    int iters = 3;
    uint64_t seed = 20261210ULL;
    int profile = 0;
    double min_gbps = 2.0;
    const char *json_path = NULL;

    for (int i = 1; i < argc; ++i) {
        const char *a = argv[i];
        if (!strcmp(a, "--n") && i + 1 < argc) npat = strtoull(argv[++i], NULL, 10);
        else if (!strcmp(a, "--mb") && i + 1 < argc) mb = strtoull(argv[++i], NULL, 10);
        else if (!strcmp(a, "--iters") && i + 1 < argc) iters = atoi(argv[++i]);
        else if (!strcmp(a, "--seed") && i + 1 < argc) seed = strtoull(argv[++i], NULL, 10);
        else if (!strcmp(a, "--min-gbps") && i + 1 < argc) min_gbps = atof(argv[++i]);
        else if (!strcmp(a, "--json") && i + 1 < argc) json_path = argv[++i];
        else if (!strcmp(a, "--profile") && i + 1 < argc) {
            const char *c = argv[++i];
            if (!strcmp(c, "binary")) profile = 0;
            else if (!strcmp(c, "keyword")) profile = 1;
            else if (!strcmp(c, "dense")) profile = 2;
            else { fprintf(stderr, "bench: bad --profile %s\n", c); return 2; }
        } else if (!strcmp(a, "--help") || !strcmp(a, "-h")) {
            printf("Usage: bench_scan [--profile binary|keyword|dense] "
                   "[--n N] [--mb M] [--iters K] [--seed S] "
                   "[--min-gbps G] [--json PATH]\n");
            return 0;
        } else {
            fprintf(stderr, "bench: unknown argument %s\n", a);
            return 2;
        }
    }
    if (iters < 1) iters = 1;
    const char *profile_name[] = {"binary", "keyword", "dense"};
    size_t embed_count = profile == 2 ? 4000 : 3000;
    if (profile == 1 && npat == 120000) npat = 100000;

    PatternSet ps;
    if (build_patterns(npat, profile, seed, &ps) != 0) {
        fprintf(stderr, "bench: pattern generation failed\n");
        return 1;
    }
    size_t input_bytes = mb * 1024ULL * 1024ULL;
    uint32_t tail_pid = 0, tail_start = 0;
    uint8_t *input = build_corpus(input_bytes, &ps, profile, embed_count,
                                  &tail_pid, &tail_start);
    if (!input) { fprintf(stderr, "bench: corpus allocation failed\n"); return 1; }

    ms_scanner *sc = ms_create(ps.pats, ps.n);
    if (!sc) {
        fprintf(stderr, "bench: ms_create failed: %s\n", ms_last_error());
        return 1;
    }
    size_t pbytes = ms_pattern_text_bytes(sc);
    size_t ibytes = ms_index_bytes(sc);

    ms_hit_vec vec;
    ms_hit_vec_init(&vec);
    if (ms_scan(sc, input, input_bytes, &vec) != 0) {
        fprintf(stderr, "bench: warmup scan failed: %s\n", ms_last_error());
        return 1;
    }
    int tail_ok = 0;
    size_t hits = vec.n;
    for (size_t i = 0; i < vec.n; ++i) {
        if (vec.items[i].pid == tail_pid && vec.items[i].start == tail_start &&
            vec.items[i].end == (uint32_t)input_bytes) {
            tail_ok = 1;
            break;
        }
    }
    if (!tail_ok)
        fprintf(stderr, "bench: TAIL MARKER MISSING pid=%u start=%u end=%zu\n",
                tail_pid, tail_start, input_bytes);

    double *gbps = calloc((size_t)iters, sizeof(double));
    for (int it = 0; it < iters; ++it) {
        vec.n = 0;
        double t0 = now_seconds();
        if (ms_scan(sc, input, input_bytes, &vec) != 0) {
            fprintf(stderr, "bench: timed scan failed: %s\n", ms_last_error());
            return 1;
        }
        double dt = now_seconds() - t0;
        gbps[it] = (double)input_bytes / dt / 1e9;
        hits = vec.n;
    }
    double *sorted = malloc((size_t)iters * sizeof(double));
    memcpy(sorted, gbps, (size_t)iters * sizeof(double));
    qsort(sorted, (size_t)iters, sizeof(double), cmp_double);
    double median = sorted[iters / 2];
    double best = sorted[iters - 1];
    int speed_ok = median >= min_gbps;
    int gate_ok = speed_ok && tail_ok;

    printf("multiscan bench [%s]: patterns=%zu P=%zu KiB index=%zu KiB ratio=%.3f "
           "input=%zu MiB hits=%zu tail=%s\n",
           profile_name[profile], npat, pbytes / 1024, ibytes / 1024,
           pbytes ? (double)ibytes / (double)pbytes : 0.0, mb, hits,
           tail_ok ? "OK" : "MISSING");
    for (int i = 0; i < iters; ++i)
        printf("  iter %d: %.3f GB/s\n", i + 1, gbps[i]);
    printf("  median=%.3f GB/s best=%.3f GB/s gate(>=%.1f)=%s tail=%s\n",
           median, best, min_gbps, speed_ok ? "PASS" : "FAIL",
           tail_ok ? "OK" : "MISSING");

    write_json(json_path, profile_name[profile], npat, pbytes, ibytes,
               input_bytes, hits, tail_ok, gbps, iters, median, best,
               min_gbps, gate_ok);

    free(sorted);
    free(gbps);
    ms_hit_vec_free(&vec);
    ms_destroy(sc);
    free(input);
    free(ps.pats);
    free(ps.poff);
    free(ps.pblob);
    return gate_ok ? 0 : 1;
}
