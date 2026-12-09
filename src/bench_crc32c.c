#define _POSIX_C_SOURCE 200809L

#include "crc32c_stream.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    size_t chunk_size;
    double median_gbps;
    double best_gbps;
    uint32_t checksum;
    int passes_gate;
} benchmark_case;

static double monotonic_seconds(void) {
    struct timespec timestamp;
    clock_gettime(CLOCK_MONOTONIC, &timestamp);
    return (double)timestamp.tv_sec + (double)timestamp.tv_nsec * 1.0e-9;
}

static int compare_double(const void *left, const void *right) {
    double a = *(const double *)left;
    double b = *(const double *)right;
    if (a < b) {
        return -1;
    }
    if (a > b) {
        return 1;
    }
    return 0;
}

static int parse_size(const char *text, size_t *value) {
    if (text == NULL || *text == '\0') {
        return -1;
    }
    char *end = NULL;
    errno = 0;
    unsigned long long parsed = strtoull(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0') {
        return -1;
    }
    *value = (size_t)parsed;
    return 0;
}

static void print_usage(FILE *output) {
    fprintf(output,
            "Usage: bench_crc32c [--bytes N] [--iterations N] [--chunk-size N] "
            "[--pattern standard|all|tiny] [--required-gbps X] [--json PATH]\n");
}

static int run_case(const uint8_t *data, size_t bytes, size_t chunk_size,
                    int iterations, double required_gbps, benchmark_case *result) {
    double *rates = calloc((size_t)iterations, sizeof(*rates));
    if (rates == NULL) {
        fprintf(stderr, "bench: out of memory\n");
        return -1;
    }

    uint32_t checksum = 0;
    for (int iteration = 0; iteration < iterations; ++iteration) {
        crc32c_status_t status;
        double start = monotonic_seconds();

        if (chunk_size == 0) {
            checksum = crc32c_compute(data, bytes);
        } else {
            crc32c_stream_t stream;
            status = crc32c_stream_init(&stream);
            if (status != CRC32C_OK) {
                free(rates);
                return -1;
            }

            size_t offset = 0;
            while (offset < bytes) {
                size_t length = bytes - offset;
                if (length > chunk_size) {
                    length = chunk_size;
                }
                status = crc32c_stream_update(&stream, data + offset, length);
                if (status != CRC32C_OK) {
                    fprintf(stderr, "bench: update failed: %s\n",
                            crc32c_status_string(status));
                    free(rates);
                    return -1;
                }
                offset += length;
            }

            status = crc32c_stream_final(&stream, &checksum);
            if (status != CRC32C_OK) {
                free(rates);
                return -1;
            }
        }

        double elapsed = monotonic_seconds() - start;
        rates[iteration] = (double)bytes / elapsed / 1.0e9;
    }

    qsort(rates, (size_t)iterations, sizeof(*rates), compare_double);
    if (iterations % 2 == 1) {
        result->median_gbps = rates[iterations / 2];
    } else {
        result->median_gbps =
            (rates[iterations / 2 - 1] + rates[iterations / 2]) * 0.5;
    }
    result->best_gbps = rates[iterations - 1];
    result->checksum = checksum;
    result->chunk_size = chunk_size;
    result->passes_gate = result->median_gbps >= required_gbps;

    free(rates);
    return 0;
}

int main(int argc, char **argv) {
    size_t bytes = 256U * 1024U * 1024U;
    int iterations = 5;
    double required_gbps = 5.0;
    const char *json_path = NULL;
    const char *pattern = "standard";
    size_t explicit_chunk = 0;
    int has_explicit_chunk = 0;

    for (int index = 1; index < argc; ++index) {
        const char *argument = argv[index];
        if (strcmp(argument, "--help") == 0 || strcmp(argument, "-h") == 0) {
            print_usage(stdout);
            return 0;
        } else if (strcmp(argument, "--bytes") == 0) {
            if (++index >= argc || parse_size(argv[index], &bytes) != 0 || bytes == 0) {
                fprintf(stderr, "bench: --bytes requires a positive size\n");
                return 2;
            }
        } else if (strcmp(argument, "--iterations") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "bench: --iterations requires a value\n");
                return 2;
            }
            iterations = atoi(argv[index]);
            if (iterations <= 0) {
                fprintf(stderr, "bench: --iterations must be positive\n");
                return 2;
            }
        } else if (strcmp(argument, "--required-gbps") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "bench: --required-gbps requires a value\n");
                return 2;
            }
            required_gbps = strtod(argv[index], NULL);
        } else if (strcmp(argument, "--json") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "bench: --json requires a path\n");
                return 2;
            }
            json_path = argv[index];
        } else if (strcmp(argument, "--pattern") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "bench: --pattern requires a name\n");
                return 2;
            }
            pattern = argv[index];
        } else if (strcmp(argument, "--chunk-size") == 0) {
            if (++index >= argc || parse_size(argv[index], &explicit_chunk) != 0) {
                fprintf(stderr, "bench: --chunk-size requires a size\n");
                return 2;
            }
            has_explicit_chunk = 1;
        } else {
            fprintf(stderr, "bench: unknown argument '%s'\n", argument);
            print_usage(stderr);
            return 2;
        }
    }

    /* The speed gate models real scan reads; one-byte API granularity is
     * covered by the "all"/"tiny" patterns and correctness tests. */
    static const size_t standard_chunks[] = {
        64, 4096, CRC32C_RECOMMENDED_CHUNK_SIZE, 65536, 1048576, 0
    };
    static const size_t all_chunks[] = {
        1, 7, 8, 64, 4096, CRC32C_RECOMMENDED_CHUNK_SIZE, 65536, 1048576, 0
    };
    static const size_t tiny_chunks[] = {1, 2, 3, 7, 8, 16, 64};

    const size_t *chunks = standard_chunks;
    size_t case_count = sizeof(standard_chunks) / sizeof(standard_chunks[0]);
    if (has_explicit_chunk) {
        chunks = &explicit_chunk;
        case_count = 1;
    } else if (strcmp(pattern, "all") == 0) {
        chunks = all_chunks;
        case_count = sizeof(all_chunks) / sizeof(all_chunks[0]);
    } else if (strcmp(pattern, "tiny") == 0) {
        chunks = tiny_chunks;
        case_count = sizeof(tiny_chunks) / sizeof(tiny_chunks[0]);
    } else if (strcmp(pattern, "standard") != 0) {
        fprintf(stderr, "bench: unknown pattern '%s'\n", pattern);
        return 2;
    }

    uint8_t *data = malloc(bytes);
    if (data == NULL) {
        fprintf(stderr, "bench: cannot allocate %zu bytes\n", bytes);
        return 1;
    }
    uint64_t generator = UINT64_C(0x9E3779B97F4A7C15);
    for (size_t offset = 0; offset < bytes; ++offset) {
        generator ^= generator << 13;
        generator ^= generator >> 7;
        generator ^= generator << 17;
        data[offset] = (uint8_t)(generator >> ((offset & 7U) * 8U));
    }

    benchmark_case *results = calloc(case_count, sizeof(*results));
    if (results == NULL) {
        free(data);
        fprintf(stderr, "bench: out of memory\n");
        return 1;
    }

    int overall_passed = 1;
    printf("crc32c-stream benchmark: %zu bytes, %d iterations, SSE4.2=%s\n",
           bytes, iterations, crc32c_hardware_supported() ? "yes" : "no");
    for (size_t index = 0; index < case_count; ++index) {
        if (run_case(data, bytes, chunks[index], iterations, required_gbps,
                     &results[index]) != 0) {
            free(results);
            free(data);
            return 1;
        }
        const benchmark_case *result = &results[index];
        overall_passed &= result->passes_gate;
        printf("  %-9s chunk=%8zu  median=%9.3f GB/s  best=%9.3f GB/s  "
               "crc=%08" PRIx32 "  gate=%s\n",
               chunks[index] == 0 ? "one-shot" : "stream",
               chunks[index], result->median_gbps, result->best_gbps,
               result->checksum, result->passes_gate ? "PASS" : "FAIL");
    }

    FILE *json = json_path != NULL ? fopen(json_path, "w") : stdout;
    if (json == NULL) {
        fprintf(stderr, "bench: cannot open JSON output '%s': %s\n",
                json_path, strerror(errno));
        free(results);
        free(data);
        return 2;
    }

    fprintf(json, "{\n");
    fprintf(json, "  \"library\": \"crc32c-stream\",\n");
    fprintf(json, "  \"version\": \"%s\",\n", CRC32C_LIBRARY_VERSION);
    fprintf(json, "  \"pattern\": \"%s\",\n", has_explicit_chunk ? "explicit" : pattern);
    fprintf(json, "  \"hardware_sse42\": %s,\n",
            crc32c_hardware_supported() ? "true" : "false");
    fprintf(json, "  \"bytes\": %zu,\n", bytes);
    fprintf(json, "  \"iterations\": %d,\n", iterations);
    fprintf(json, "  \"context_bytes\": %zu,\n", crc32c_stream_context_size());
    fprintf(json, "  \"checkpoint_bytes\": %u,\n", (unsigned)CRC32C_CHECKPOINT_SIZE);
    fprintf(json, "  \"library_heap_bytes\": 0,\n");
    fprintf(json, "  \"required_gbps\": %.6f,\n", required_gbps);
    fprintf(json, "  \"cases\": [\n");
    for (size_t index = 0; index < case_count; ++index) {
        const benchmark_case *result = &results[index];
        fprintf(json, "    {\n");
        fprintf(json, "      \"mode\": \"%s\",\n",
                result->chunk_size == 0 ? "one_shot" : "stream");
        fprintf(json, "      \"chunk_size\": %zu,\n", result->chunk_size);
        fprintf(json, "      \"median_gbps\": %.6f,\n", result->median_gbps);
        fprintf(json, "      \"best_gbps\": %.6f,\n", result->best_gbps);
        fprintf(json, "      \"checksum\": \"%08" PRIx32 "\",\n", result->checksum);
        fprintf(json, "      \"passed_gate\": %s\n",
                result->passes_gate ? "true" : "false");
        fprintf(json, "    }%s\n", index + 1 == case_count ? "" : ",");
    }
    fprintf(json, "  ],\n");
    fprintf(json, "  \"passed\": %s\n", overall_passed ? "true" : "false");
    fprintf(json, "}\n");

    if (json_path != NULL) {
        if (fclose(json) != 0) {
            fprintf(stderr, "bench: cannot close JSON output: %s\n", strerror(errno));
            free(results);
            free(data);
            return 2;
        }
        printf("wrote %s\n", json_path);
    }

    free(results);
    free(data);
    return overall_passed ? 0 : 1;
}
