#define _POSIX_C_SOURCE 200809L

#include "lz4frame.h"
#include "../tools/lz4_fixture.h"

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

typedef struct {
    const uint8_t *data;
    size_t length;
    size_t position;
    size_t chunk_size;
} BenchSource;

static lz4f_status bench_source_read(void *context, uint8_t *destination,
                                     size_t capacity, size_t *read_count) {
    BenchSource *source = (BenchSource *)context;
    size_t wanted = capacity;
    if (source->chunk_size < wanted)
        wanted = source->chunk_size;
    size_t available = source->length - source->position;
    size_t count = wanted < available ? wanted : available;
    memcpy(destination, source->data + source->position, count);
    source->position += count;
    *read_count = count;
    return LZ4F_OK;
}

static lz4f_status bench_null_write(void *context, const uint8_t *data,
                                     size_t size) {
    (void)context;
    (void)data;
    (void)size;
    return LZ4F_OK;
}

typedef struct {
    double seconds;
    uint64_t output_bytes;
    uint64_t peak_buffer_bytes;
    uint64_t blocks;
} BenchRun;

static BenchRun run_decode_once(const ByteBuffer *frame, size_t chunk_size) {
    BenchSource source_context = {
        frame->data, frame->length, 0, chunk_size};
    lz4f_source source = {&source_context, bench_source_read};
    lz4f_sink sink = {NULL, bench_null_write};
    lz4f_options options;
    memset(&options, 0, sizeof(options));
    options.require_lz4_frame = 1;

    lz4f_report report;
    uint64_t start = monotonic_ns();
    lz4f_status status = lz4f_decode(&source, &sink, &options, &report);
    uint64_t end = monotonic_ns();
    if (status != LZ4F_OK) {
        fprintf(stderr, "benchmark decode failed: %s\n",
                lz4f_strerror(status));
        if (report.message[0] != '\0')
            fprintf(stderr, "%s\n", report.message);
        exit(1);
    }

    BenchRun run = {
        .seconds = (double)(end - start) / 1000000000.0,
        .output_bytes = report.output_bytes,
        .peak_buffer_bytes = report.peak_buffer_bytes,
        .blocks = report.blocks,
    };
    return run;
}

static void generate_block(uint8_t *block, size_t length,
                           uint64_t global_offset, int mixed) {
    static uint8_t pattern[256];
    static int pattern_initialized = 0;
    if (!pattern_initialized) {
        for (size_t i = 0; i < sizeof(pattern); ++i)
            pattern[i] = (uint8_t)(i * 31 + 7);
        pattern_initialized = 1;
    }

    for (size_t i = 0; i < length; ++i) {
        uint64_t offset = global_offset + i;
        if (!mixed || (i & 4095U) < 256U) {
            block[i] = pattern[i & 255U];
        } else {
            uint32_t x = (uint32_t)(offset * 1103515245ULL + 12345ULL);
            block[i] = (uint8_t)((x >> 16) & 0xFFU);
        }
    }
}

static int write_json_report(const char *path, const char *workload,
                              uint64_t input_bytes, size_t compressed_bytes,
                              uint32_t max_block_size, int linked,
                              int iterations, const double *times,
                              double best_seconds, double median_seconds,
                              double best_mb_per_s, double best_mib_per_s,
                              uint64_t peak_bytes, int pass) {
    FILE *file = fopen(path, "w");
    if (file == NULL) {
        fprintf(stderr, "cannot write %s\n", path);
        return 0;
    }
    fprintf(file,
            "{\n"
            "  \"workload\": \"%s\",\n"
            "  \"decoded_bytes\": %llu,\n"
            "  \"compressed_frame_bytes\": %zu,\n"
            "  \"max_block_size\": %u,\n"
            "  \"linked\": %d,\n"
            "  \"iterations\": %d,\n"
            "  \"best_seconds\": %.6f,\n"
            "  \"median_seconds\": %.6f,\n"
            "  \"best_mb_per_s\": %.2f,\n"
            "  \"best_mib_per_s\": %.2f,\n"
            "  \"peak_buffer_bytes\": %llu,\n"
            "  \"buffer_ratio\": %.4f,\n"
            "  \"threshold_mb_per_s\": 500.0,\n"
            "  \"pass\": %s,\n"
            "  \"samples_seconds\": [",
            workload, (unsigned long long)input_bytes, compressed_bytes,
            max_block_size, linked, iterations, best_seconds,
            median_seconds, best_mb_per_s, best_mib_per_s,
            (unsigned long long)peak_bytes,
            (double)peak_bytes / (double)max_block_size,
            pass ? "true" : "false");
    for (int i = 0; i < iterations; ++i)
        fprintf(file, "%s%.9f", i == 0 ? "" : ", ", times[i]);
    fputs("]\n}\n", file);
    fclose(file);
    return 1;
}

int main(int argc, char **argv) {
    uint64_t target_bytes = 64ULL * 1024ULL * 1024ULL;
    uint8_t max_index = 7;
    int linked = 0;
    int mixed = 1;
    int iterations = 5;
    const char *report_path = "artifacts/benchmark-report.json";
    const char *file_path = NULL;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--bytes") == 0 && i + 1 < argc) {
            target_bytes = strtoull(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--max-index") == 0 && i + 1 < argc) {
            max_index = (uint8_t)strtoul(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--linked") == 0) {
            linked = 1;
        } else if (strcmp(argv[i], "--rle") == 0) {
            mixed = 0;
        } else if (strcmp(argv[i], "--iterations") == 0 && i + 1 < argc) {
            iterations = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--report") == 0 && i + 1 < argc) {
            report_path = argv[++i];
        } else if (strcmp(argv[i], "--file") == 0 && i + 1 < argc) {
            file_path = argv[++i];
        } else if (strcmp(argv[i], "-h") == 0 ||
                   strcmp(argv[i], "--help") == 0) {
            printf("Usage: lz4frame_bench [--bytes N] [--max-index 4..7] "
                   "[--linked] [--rle] [--iterations N] "
                   "[--report PATH] [--file PATH]\n");
            return 0;
        } else {
            fprintf(stderr, "unknown argument '%s'\n", argv[i]);
            return 2;
        }
    }
    if (max_index < 4 || max_index > 7 || iterations < 1) {
        fprintf(stderr, "invalid benchmark options\n");
        return 2;
    }

    ByteBuffer frame = {0};
    uint32_t max_block_size = 65536U << (2U * (max_index - 4U));
    uint64_t decoded_bytes = 0;

    if (file_path != NULL) {
        FILE *file = fopen(file_path, "rb");
        if (file == NULL) {
            fprintf(stderr, "cannot open %s\n", file_path);
            return 2;
        }
        fseek(file, 0, SEEK_END);
        long size = ftell(file);
        fseek(file, 0, SEEK_SET);
        if (size < 0 || !bb_reserve(&frame, (size_t)size)) {
            fclose(file);
            return 2;
        }
        frame.length = (size_t)fread(frame.data, 1, (size_t)size, file);
        fclose(file);
        lz4f_report probe;
        BenchSource source_context = {frame.data, frame.length, 0, 65536};
        lz4f_source source = {&source_context, bench_source_read};
        lz4f_sink sink = {NULL, bench_null_write};
        lz4f_options options;
        memset(&options, 0, sizeof(options));
        if (lz4f_decode(&source, &sink, &options, &probe) != LZ4F_OK) {
            fprintf(stderr, "benchmark file is not a valid LZ4 stream\n");
            return 1;
        }
        decoded_bytes = probe.output_bytes;
        max_block_size = probe.max_block_size ? probe.max_block_size
                                              : max_block_size;
        max_index = probe.block_max_index ? probe.block_max_index : max_index;
        linked = !probe.independent;
    } else {
        FrameWriter writer;
        frame_writer_begin(&writer, max_index, !linked, 1, 1, 0, 0);
        uint8_t *block = (uint8_t *)malloc(max_block_size);
        if (block == NULL) {
            fprintf(stderr, "allocation failed\n");
            return 2;
        }

        uint64_t remaining = target_bytes;
        uint64_t global_offset = 0;
        while (remaining > 0) {
            size_t block_length = remaining > max_block_size
                                       ? max_block_size
                                       : (size_t)remaining;
            generate_block(block, block_length, global_offset, mixed);
            if (!frame_writer_add_raw_block(&writer, block, block_length)) {
                fprintf(stderr, "fixture encoder failed\n");
                return 2;
            }
            global_offset += block_length;
            remaining -= block_length;
            decoded_bytes += block_length;
        }
        free(block);
        frame_writer_finish(&writer);
        frame = writer.output;
    }

    run_decode_once(&frame, LZ4F_IO_BUFFER_SIZE);
    double *times = (double *)malloc((size_t)iterations * sizeof(double));
    if (times == NULL)
        return 2;
    double best = 1e100;
    uint64_t peak = 0;
    uint64_t blocks = 0;
    for (int i = 0; i < iterations; ++i) {
        BenchRun run = run_decode_once(&frame, LZ4F_IO_BUFFER_SIZE);
        times[i] = run.seconds;
        if (run.seconds < best)
            best = run.seconds;
        if (run.peak_buffer_bytes > peak)
            peak = run.peak_buffer_bytes;
        blocks = run.blocks;
        double mb = (double)run.output_bytes / run.seconds / 1000000.0;
        printf("run %d: %.6f s  %.2f MB/s  (%.2f MiB/s)  blocks=%llu\n",
               i + 1, run.seconds, mb, mb / 1.048576,
               (unsigned long long)run.blocks);
    }

    double *sorted = (double *)malloc((size_t)iterations * sizeof(double));
    if (sorted == NULL)
        return 2;
    memcpy(sorted, times, (size_t)iterations * sizeof(double));
    for (int i = 0; i < iterations; ++i)
        for (int j = i + 1; j < iterations; ++j)
            if (sorted[j] < sorted[i]) {
                double temporary = sorted[i];
                sorted[i] = sorted[j];
                sorted[j] = temporary;
            }
    double median = sorted[iterations / 2];
    free(sorted);

    double best_mb = (double)decoded_bytes / best / 1000000.0;
    double best_mib = (double)decoded_bytes / best / 1048576.0;
    int pass = best_mb >= 500.0 &&
               (double)peak <= 1.2 * (double)max_block_size;
    printf("summary: %llu decoded bytes, %zu compressed bytes, %llu blocks, "
           "best %.2f MB/s (%.2f MiB/s), median %.2f MB/s, buffer ratio "
           "%.4f, gate=%s\n",
           (unsigned long long)decoded_bytes, frame.length,
           (unsigned long long)blocks, best_mb, best_mib,
           (double)decoded_bytes / median / 1000000.0,
           (double)peak / (double)max_block_size, pass ? "PASS" : "FAIL");

    if (report_path != NULL) {
        if (!write_json_report(report_path, mixed ? "mixed" : "rle",
                               decoded_bytes, frame.length, max_block_size,
                               linked, iterations, times, best, median,
                               best_mb, best_mib, peak, pass))
            return 2;
    }

    free(times);
    bb_free(&frame);
    return pass ? 0 : 1;
}
