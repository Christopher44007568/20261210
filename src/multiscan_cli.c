/*
 * multiscan command line interface.
 *
 *   multiscan scan --patterns FILE [--input FILE|-]
 *                  [--ignore-case] [--format tsv|json]
 *                  [--stats] [--help] [--version]
 *
 * Pattern files are UTF-8/text keyword lists separated by '\n'. The bytes of
 * each line (excluding the delimiter) are the pattern exactly; a trailing
 * '\r' is kept as part of the pattern. A single final newline terminates the
 * last line without creating an empty pattern; a blank line in the middle is
 * a genuine empty pattern. For arbitrary binary pattern sets use the Python
 * API (multiscan.Scanner).
 */
#include "multiscan.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now_seconds(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static int read_all_fd(FILE *f, uint8_t **out, size_t *out_len) {
    size_t cap = 1 << 16;
    size_t len = 0;
    uint8_t *buf = malloc(cap);
    if (!buf) return -1;
    for (;;) {
        if (len == cap) {
            size_t nc = cap * 2;
            uint8_t *nb = realloc(buf, nc);
            if (!nb) { free(buf); return -1; }
            buf = nb;
            cap = nc;
        }
        size_t got = fread(buf + len, 1, cap - len, f);
        len += got;
        if (got == 0) {
            if (ferror(f)) { free(buf); return -1; }
            break;
        }
    }
    *out = buf;
    *out_len = len;
    return 0;
}

static int read_file_or_stdin(const char *path, uint8_t **out, size_t *out_len) {
    FILE *f = (path && strcmp(path, "-") != 0) ? fopen(path, "rb") : stdin;
    if (!f) {
        fprintf(stderr, "multiscan: cannot open %s: %s\n", path ? path : "<stdin>",
                strerror(errno));
        return -1;
    }
    int rc = read_all_fd(f, out, out_len);
    if (f != stdin) fclose(f);
    return rc;
}

/* Split the pattern blob into lines. Returns allocated ms_pattern array and
 * keeps the backing blob alive through *blob_out. */
static ms_pattern *parse_patterns(uint8_t *blob, size_t plen, int ignore_case,
                                  size_t *n_out) {
    /* Count lines first (number of '\n' plus one), then fill. */
    size_t lines = 1;
    for (size_t i = 0; i < plen; ++i) if (blob[i] == '\n') lines++;
    if (plen == 0) lines = 0;

    ms_pattern *pats = calloc(lines ? lines : 1, sizeof(ms_pattern));
    if (!pats) return NULL;

    if (plen == 0) {
        *n_out = 0;
        return pats;
    }

    size_t n = 0;
    size_t start = 0;
    for (size_t i = 0; i <= plen; ++i) {
        if (i == plen || blob[i] == '\n') {
            size_t end = i;
            /* Drop only the synthetic empty segment produced by a final
             * newline after the last real line. */
            if (i == plen && end == start && plen != 0 && blob[plen - 1] == '\n'
                && n > 0) {
                break;
            }
            pats[n].data = blob + start;
            pats[n].len = end - start;
            pats[n].case_mode = ignore_case ? MS_CASE_ASCII_INSENSITIVE
                                            : MS_CASE_SENSITIVE;
            n++;
            start = i + 1;
        }
    }
    *n_out = n;
    return pats;
}

static void print_usage(FILE *f) {
    fprintf(f,
        "Usage: multiscan scan --patterns FILE [--input FILE|-] "
        "[--ignore-case] [--format tsv|json] [--stats] [--version] [--help]\n"
        "\n"
        "Output (tsv, default): one line per hit: pid\\tstart\\tend\n"
        "Output (json): {\"hits\":[[pid,start,end],...]}\n"
        "Hit order: start asc, length desc, pid asc (canonical reference order).\n");
}

int main(int argc, char **argv) {
    const char *patterns_path = NULL;
    const char *input_path = NULL;
    int ignore_case = 0;
    int as_json = 0;
    int show_stats = 0;

    for (int i = 1; i < argc; ++i) {
        const char *a = argv[i];
        if (!strcmp(a, "--help") || !strcmp(a, "-h")) {
            print_usage(stdout);
            return 0;
        }
        if (!strcmp(a, "--version") || !strcmp(a, "-V")) {
            printf("multiscan %s\n", ms_version_string());
            return 0;
        } else if (!strcmp(a, "--patterns") && i + 1 < argc) {
            patterns_path = argv[++i];
        } else if (!strcmp(a, "--input") && i + 1 < argc) {
            input_path = argv[++i];
        } else if (!strcmp(a, "--ignore-case") || !strcmp(a, "-i")) {
            ignore_case = 1;
        } else if (!strcmp(a, "--format") && i + 1 < argc) {
            const char *fmt = argv[++i];
            if (!strcmp(fmt, "json")) as_json = 1;
            else if (!strcmp(fmt, "tsv")) as_json = 0;
            else { fprintf(stderr, "multiscan: unknown format %s\n", fmt); return 2; }
        } else if (!strcmp(a, "--stats")) {
            show_stats = 1;
        } else if (!strcmp(a, "scan")) {
            /* explicit subcommand, accepted */
        } else {
            fprintf(stderr, "multiscan: unknown argument '%s'\n", a);
            print_usage(stderr);
            return 2;
        }
    }

    if (!patterns_path) {
        fprintf(stderr, "multiscan: --patterns FILE is required\n");
        print_usage(stderr);
        return 2;
    }

    uint8_t *pblob = NULL;
    size_t plen = 0;
    if (read_file_or_stdin(patterns_path, &pblob, &plen) != 0) return 1;

    size_t npat = 0;
    ms_pattern *pats = parse_patterns(pblob, plen, ignore_case, &npat);
    if (!pats) {
        fprintf(stderr, "multiscan: out of memory parsing patterns\n");
        free(pblob);
        return 1;
    }

    uint8_t *input = NULL;
    size_t ilen = 0;
    if (read_file_or_stdin(input_path, &input, &ilen) != 0) {
        free(pats); free(pblob);
        return 1;
    }

    ms_scanner *sc = ms_create(pats, npat);
    if (!sc) {
        fprintf(stderr, "multiscan: failed to build index: %s\n", ms_last_error());
        free(input); free(pats); free(pblob);
        return 1;
    }

    ms_hit_vec hits;
    ms_hit_vec_init(&hits);
    double t0 = now_seconds();
    int rc = ms_scan(sc, input, ilen, &hits);
    double dt = now_seconds() - t0;
    if (rc != 0) {
        fprintf(stderr, "multiscan: scan failed: %s\n", ms_last_error());
        ms_hit_vec_free(&hits);
        ms_destroy(sc);
        free(input); free(pats); free(pblob);
        return 1;
    }

    if (as_json) {
        fputs("{\"hits\":[", stdout);
        for (size_t i = 0; i < hits.n; ++i) {
            const ms_hit *h = &hits.items[i];
            if (i) fputc(',', stdout);
            printf("[%" PRIu32 ",%" PRIu32 ",%" PRIu32 "]", h->pid, h->start,
                   h->end);
        }
        fputs("]}\n", stdout);
    } else {
        for (size_t i = 0; i < hits.n; ++i) {
            const ms_hit *h = &hits.items[i];
            printf("%" PRIu32 "\t%" PRIu32 "\t%" PRIu32 "\n", h->pid, h->start,
                   h->end);
        }
    }

    if (show_stats) {
        double gbps = dt > 0 ? (double)ilen / dt / 1e9 : 0.0;
        size_t pb = ms_pattern_text_bytes(sc);
        size_t ib = ms_index_bytes(sc);
        fprintf(stderr,
                "scanned_bytes=%zu hits=%zu seconds=%.6f gb_per_s=%.3f "
                "patterns=%zu pattern_bytes=%zu index_bytes=%zu index_ratio=%.3f "
                "generation=%" PRIu64 "\n",
                ilen, hits.n, dt, gbps, npat, pb, ib,
                pb ? (double)ib / (double)pb : 0.0, ms_generation(sc));
    }

    ms_hit_vec_free(&hits);
    ms_destroy(sc);
    free(input);
    free(pats);
    free(pblob);
    return 0;
}
