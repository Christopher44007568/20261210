#define _POSIX_C_SOURCE 200809L

#include "gzflow.h"
#include "gzflow_fixture.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint64_t monotonic_ns(void) {
    struct timespec value;
    clock_gettime(CLOCK_MONOTONIC, &value);
    return (uint64_t)value.tv_sec * 1000000000ULL +
           (uint64_t)value.tv_nsec;
}

static void fill_workload(uint8_t *buffer, size_t length) {
    uint64_t state = 0x9E3779B97F4A7C15ULL;
    for (size_t i = 0; i < length; ++i) {
        if ((i & 4095U) < 256U) {
            buffer[i] = (uint8_t)(i * 31U + 7U);
        } else {
            state = state * 6364136223846793005ULL + 1442695040888963407ULL;
            buffer[i] = (uint8_t)(state >> 33);
        }
    }
}

typedef struct BenchRun {
    double seconds;
    uint64_t output_bytes;
    size_t peak_decoder_bytes;
    size_t peak_window_bytes;
    gzflow_status status;
    char message[256];
} BenchRun;

static BenchRun run_once(const uint8_t *compressed, size_t compressed_length,
                         size_t chunk_size, int strict) {
    gzflow_memory_source memory_source;
    gzflow_memory_source_init(&memory_source, compressed, compressed_length,
                              chunk_size, 0, 0);
    gzflow_source source = gzflow_memory_source_as_source(&memory_source);

    gzflow_options options;
    memset(&options, 0, sizeof(options));
    options.strict_verified_publish = strict;

    gzflow_report report;
    gzflow_report_init(&report);

    uint64_t start = monotonic_ns();
    gzflow_status status = gzflow_decode(&source, NULL, &options, &report);
    uint64_t end = monotonic_ns();

    BenchRun run;
    memset(&run, 0, sizeof(run));
    run.seconds = (double)(end - start) / 1000000000.0;
    run.output_bytes = report.output_bytes;
    run.peak_decoder_bytes = report.peak_decoder_bytes;
    run.peak_window_bytes = report.peak_window_bytes;
    run.status = status;
    snprintf(run.message, sizeof(run.message), "%s", report.message);
    gzflow_report_free(&report);
    return run;
}

static int compare_double(const void *left, const void *right) {
    double a = *(const double *)left;
    double b = *(const double *)right;
    if (a < b)
        return -1;
    if (a > b)
        return 1;
    return 0;
}

static int write_report(const char *path, const char *mode,
                        uint64_t decoded_bytes, size_t compressed_bytes,
                        size_t chunk_size, int iterations,
                        const double *times, double best_seconds,
                        double median_seconds, double best_mb_per_s,
                        double best_mib_per_s, size_t peak_bytes,
                        double buffer_ratio, int throughput_pass,
                        int memory_pass, int pass) {
    FILE *file = path == NULL ? stdout : fopen(path, "w");
    if (file == NULL) {
        fprintf(stderr, "cannot write report %s\n", path);
        return 0;
    }
    fprintf(file,
            "{\n"
            "  \"mode\": \"%s\",\n"
            "  \"decoded_bytes\": %llu,\n"
            "  \"compressed_bytes\": %zu,\n"
            "  \"chunk_size\": %zu,\n"
            "  \"iterations\": %d,\n"
            "  \"best_seconds\": %.9f,\n"
            "  \"median_seconds\": %.9f,\n"
            "  \"best_mb_per_s\": %.2f,\n"
            "  \"best_mib_per_s\": %.2f,\n"
            "  \"peak_decoder_bytes\": %zu,\n"
            "  \"peak_window_bytes\": %zu,\n"
            "  \"buffer_ratio\": %.4f,\n"
            "  \"throughput_threshold_mb_per_s\": 160.0,\n"
            "  \"memory_ratio_limit\": 1.2,\n"
            "  \"throughput_pass\": %s,\n"
            "  \"memory_pass\": %s,\n"
            "  \"pass\": %s,\n"
            "  \"samples_seconds\": [",
            mode, (unsigned long long)decoded_bytes, compressed_bytes,
            chunk_size, iterations, best_seconds, median_seconds,
            best_mb_per_s, best_mib_per_s, peak_bytes,
            (size_t)GZFLOW_WINDOW_BYTES, buffer_ratio,
            throughput_pass ? "true" : "false",
            memory_pass ? "true" : "false", pass ? "true" : "false");
    for (int i = 0; i < iterations; ++i)
        fprintf(file, "%s%.9f", i == 0 ? "" : ", ", times[i]);
    fputs("]\n}\n", file);
    if (path != NULL)
        fclose(file);
    return 1;
}

int main(int argc, char **argv) {
    uint64_t target_bytes = 64ULL * 1024ULL * 1024ULL;
    size_t chunk_size = 65536;
    int iterations = 5;
    int strict = 1;
    const char *report_path = "artifacts/benchmark-report.json";
    const char *file_path = NULL;
    const char *mode = "strict";

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--bytes") == 0 && i + 1 < argc) {
            target_bytes = strtoull(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--chunk") == 0 && i + 1 < argc) {
            chunk_size = (size_t)strtoull(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--iterations") == 0 && i + 1 < argc) {
            iterations = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc) {
            mode = argv[++i];
            if (strcmp(mode, "strict") == 0)
                strict = 1;
            else if (strcmp(mode, "stream") == 0)
                strict = 0;
            else {
                fprintf(stderr, "mode must be strict or stream\n");
                return 2;
            }
        } else if (strcmp(argv[i], "--report") == 0 && i + 1 < argc) {
            report_path = argv[++i];
        } else if (strcmp(argv[i], "--file") == 0 && i + 1 < argc) {
            file_path = argv[++i];
        } else if (strcmp(argv[i], "-h") == 0 ||
                   strcmp(argv[i], "--help") == 0) {
            printf("Usage: %s [--bytes N] [--chunk N] [--iterations N] "
                   "[--mode strict|stream] [--file PATH] [--report PATH]\n",
                   argv[0]);
            return 0;
        } else {
            fprintf(stderr, "unknown argument '%s'\n", argv[i]);
            return 2;
        }
    }
    if (iterations < 1 || target_bytes == 0) {
        fprintf(stderr, "invalid benchmark options\n");
        return 2;
    }

    uint8_t *payload = NULL;
    GzBuffer encoded;
    gz_buffer_init(&encoded);
    uint64_t decoded_bytes = target_bytes;

    if (file_path != NULL) {
        FILE *file = fopen(file_path, "rb");
        if (file == NULL) {
            fprintf(stderr, "cannot open %s\n", file_path);
            return 2;
        }
        if (fseek(file, 0, SEEK_END) != 0) {
            fclose(file);
            return 2;
        }
        long length = ftell(file);
        if (length < 0 || fseek(file, 0, SEEK_SET) != 0) {
            fclose(file);
            return 2;
        }
        encoded.data = malloc((size_t)length);
        if (encoded.data == NULL) {
            fclose(file);
            return 2;
        }
        encoded.length = (size_t)fread(encoded.data, 1, (size_t)length, file);
        encoded.capacity = encoded.length;
        fclose(file);
        BenchRun probe = run_once(encoded.data, encoded.length, chunk_size,
                                 strict);
        if (probe.status != GZFLOW_OK) {
            fprintf(stderr, "benchmark file is invalid: %s\n",
                    gzflow_status_name(probe.status));
            return 1;
        }
        decoded_bytes = probe.output_bytes;
    } else {
        payload = malloc((size_t)target_bytes);
        if (payload == NULL) {
            fprintf(stderr, "cannot allocate %llu byte workload\n",
                    (unsigned long long)target_bytes);
            return 2;
        }
        fill_workload(payload, (size_t)target_bytes);
        if (!gz_fixture_make_gzip(payload, (size_t)target_bytes, 6,
                                   &encoded)) {
            fprintf(stderr, "cannot compress benchmark workload\n");
            free(payload);
            gz_buffer_free(&encoded);
            return 2;
        }
    }

    BenchRun warmup = run_once(encoded.data, encoded.length, chunk_size,
                               strict);
    if (warmup.status != GZFLOW_OK) {
        fprintf(stderr, "warmup decode failed: %s: %s\n",
                gzflow_status_name(warmup.status), warmup.message);
        free(payload);
        gz_buffer_free(&encoded);
        return 1;
    }

    double *times = malloc((size_t)iterations * sizeof(*times));
    if (times == NULL) {
        free(payload);
        gz_buffer_free(&encoded);
        return 2;
    }
    double best = 1e100;
    size_t peak_bytes = 0;
    for (int i = 0; i < iterations; ++i) {
        BenchRun run = run_once(encoded.data, encoded.length, chunk_size,
                                strict);
        if (run.status != GZFLOW_OK) {
            fprintf(stderr, "timed decode failed: %s: %s\n",
                    gzflow_status_name(run.status), run.message);
            free(times);
            free(payload);
            gz_buffer_free(&encoded);
            return 1;
        }
        times[i] = run.seconds;
        if (run.seconds < best)
            best = run.seconds;
        if (run.peak_decoder_bytes > peak_bytes)
            peak_bytes = run.peak_decoder_bytes;
        double mbps = (double)run.output_bytes / run.seconds / 1000000.0;
        printf("run %d: %.6f s  %.2f MB/s (%.2f MiB/s)  aux=%zu\n",
               i + 1, run.seconds, mbps, mbps / 1.048576,
               run.peak_decoder_bytes);
    }

    double *sorted = malloc((size_t)iterations * sizeof(*sorted));
    if (sorted == NULL) {
        free(times);
        free(payload);
        gz_buffer_free(&encoded);
        return 2;
    }
    memcpy(sorted, times, (size_t)iterations * sizeof(*sorted));
    qsort(sorted, (size_t)iterations, sizeof(*sorted), compare_double);
    double median = sorted[iterations / 2];
    double best_mb = (double)decoded_bytes / best / 1000000.0;
    double best_mib = (double)decoded_bytes / best / 1048576.0;
    double ratio = (double)peak_bytes / (double)GZFLOW_WINDOW_BYTES;
    int throughput_pass = best_mb >= 160.0;
    int memory_pass = ratio <= 1.2;
    int pass = throughput_pass && memory_pass;

    printf("best %.2f MB/s (%.2f MiB/s), median %.2f MB/s, auxiliary/window "
           "%.4f, gate %s\n", best_mb, best_mib,
           (double)decoded_bytes / median / 1000000.0, ratio,
           pass ? "PASS" : "FAIL");

    if (!write_report(report_path, mode, decoded_bytes, encoded.length,
                      chunk_size, iterations, times, best, median, best_mb,
                      best_mib, peak_bytes, ratio, throughput_pass,
                      memory_pass, pass)) {
        free(sorted);
        free(times);
        free(payload);
        gz_buffer_free(&encoded);
        return 2;
    }

    free(sorted);
    free(times);
    free(payload);
    gz_buffer_free(&encoded);
    return pass ? 0 : 1;
}
