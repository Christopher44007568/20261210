#define _POSIX_C_SOURCE 200809L

#include "jpegscan/jpeg_scan.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define ESCAPE_INTERVAL UINT64_C(65536)
#define RESTART_INTERVAL UINT64_C(1048576)

typedef struct {
    uint8_t *data;
    size_t length;
    size_t capacity;
} Buffer;

static void buffer_u8(Buffer *buffer, uint8_t value) {
    if (buffer->length + 1 > buffer->capacity) {
        size_t capacity = buffer->capacity ? buffer->capacity * 2 : 256;
        uint8_t *next = realloc(buffer->data, capacity);
        if (next == NULL) {
            fprintf(stderr, "allocation failed\n");
            exit(2);
        }
        buffer->data = next;
        buffer->capacity = capacity;
    }
    buffer->data[buffer->length++] = value;
}

static void buffer_u16(Buffer *buffer, uint16_t value) {
    buffer_u8(buffer, (uint8_t)(value >> 8));
    buffer_u8(buffer, (uint8_t)value);
}

static void buffer_marker(Buffer *buffer, uint8_t code) {
    buffer_u8(buffer, 0xFF);
    buffer_u8(buffer, code);
}

static void build_prefix(Buffer *prefix) {
    static const uint8_t frame_components[9] = {
        1, 0x22, 0,
        2, 0x11, 0,
        3, 0x11, 0
    };
    static const uint8_t scan_components[6] = {
        1, 0x00,
        2, 0x11,
        3, 0x22
    };

    buffer_marker(prefix, 0xD8);
    buffer_marker(prefix, 0xDB);
    buffer_u16(prefix, 67);
    buffer_u8(prefix, 0x00); /* 8-bit table id 0. */
    for (int index = 0; index < 64; ++index) {
        buffer_u8(prefix, (uint8_t)(index + 1));
    }

    buffer_marker(prefix, 0xC0);
    buffer_u16(prefix, 17);
    buffer_u8(prefix, 8);
    buffer_u16(prefix, 16); /* height. */
    buffer_u16(prefix, 16); /* width. */
    buffer_u8(prefix, 3);
    for (int index = 0; index < 9; ++index) {
        buffer_u8(prefix, frame_components[index]);
    }

    buffer_marker(prefix, 0xDA);
    buffer_u16(prefix, 12);
    buffer_u8(prefix, 3);
    for (int index = 0; index < 6; ++index) {
        buffer_u8(prefix, scan_components[index]);
    }
    buffer_u8(prefix, 0);  /* Ss. */
    buffer_u8(prefix, 63); /* Se. */
    buffer_u8(prefix, 0);  /* Ah/Al. */
}

static double now_seconds(void) {
    struct timespec timestamp;
    clock_gettime(CLOCK_MONOTONIC, &timestamp);
    return (double)timestamp.tv_sec + (double)timestamp.tv_nsec / 1e9;
}

static uint64_t count_positions(uint64_t first, uint64_t interval,
                               uint64_t length) {
    uint64_t count = 0;
    for (uint64_t position = first; position < length;
         position += interval) {
        ++count;
    }
    return count;
}

static void write_scheduled_markers(uint8_t *chunk, size_t chunk_size,
                                    uint64_t chunk_start,
                                    uint64_t entropy_length) {
    for (uint64_t position = 4096; position < entropy_length;
         position += ESCAPE_INTERVAL) {
        if (position >= chunk_start &&
            position + 2 <= chunk_start + chunk_size &&
            position + 2 <= entropy_length) {
            size_t local = (size_t)(position - chunk_start);
            chunk[local] = 0xFF;
            chunk[local + 1] = 0x00;
        }
    }
    for (uint64_t position = 8192; position < entropy_length;
         position += RESTART_INTERVAL) {
        uint8_t code = (uint8_t)(0xD0u + ((position / RESTART_INTERVAL) & 7u));
        if (position >= chunk_start &&
            position + 2 <= chunk_start + chunk_size &&
            position + 2 <= entropy_length) {
            size_t local = (size_t)(position - chunk_start);
            chunk[local] = 0xFF;
            chunk[local + 1] = code;
        }
    }
}

static int run_once(uint64_t total_bytes, size_t chunk_size,
                    const uint8_t *prefix, size_t prefix_length,
                    uint8_t *chunk_buffer, double *elapsed,
                    size_t *heap_bytes, uint64_t *escape_count,
                    uint64_t *restart_count) {
    jpegscan_scanner *scanner = jpegscan_scanner_create(NULL);
    const jpegscan_report *report;
    jpegscan_status status;
    uint64_t entropy_length = total_bytes - prefix_length - 2;
    uint64_t entropy_sent = 0;
    double start;

    if (scanner == NULL) {
        fprintf(stderr, "scanner allocation failed\n");
        return 1;
    }
    start = now_seconds();
    status = jpegscan_scanner_feed(scanner, prefix, prefix_length);
    if (status == JPEGSCAN_OK) {
        while (entropy_sent < entropy_length) {
            size_t take = chunk_size;
            if ((uint64_t)take > entropy_length - entropy_sent) {
                take = (size_t)(entropy_length - entropy_sent);
            }
            for (size_t index = 0; index < take; ++index) {
                uint64_t global_position = entropy_sent + index;
                chunk_buffer[index] =
                    (uint8_t)((global_position & UINT64_C(0xFE)));
            }
            write_scheduled_markers(chunk_buffer, take, entropy_sent,
                                   entropy_length);
            status = jpegscan_scanner_feed(scanner, chunk_buffer, take);
            if (status != JPEGSCAN_OK) {
                break;
            }
            entropy_sent += take;
        }
    }
    if (status == JPEGSCAN_OK) {
        static const uint8_t eoi[2] = {0xFF, 0xD9};
        status = jpegscan_scanner_feed(scanner, eoi, sizeof(eoi));
    }
    if (status == JPEGSCAN_OK) {
        status = jpegscan_scanner_finish(scanner);
    } else {
        (void)jpegscan_scanner_finish(scanner);
    }
    *elapsed = now_seconds() - start;
    report = jpegscan_scanner_report(scanner);
    *heap_bytes = jpegscan_scanner_heap_bytes(scanner);
    *escape_count = report->scan_count == 1 ?
                    report->scans[0].escape_count : 0;
    *restart_count = report->scan_count == 1 ?
                     report->scans[0].restart_count : 0;

    if (status != JPEGSCAN_OK || !report->ok || report->scan_count != 1 ||
        report->frame_count != 1) {
        fprintf(stderr, "benchmark scan failed: %s at %" PRIu64 "\n",
                report->reason, report->error_offset);
        jpegscan_scanner_destroy(scanner);
        return 1;
    }
    if (*heap_bytes >= 1024u * 1024u) {
        fprintf(stderr, "workspace budget exceeded: %zu bytes\n", *heap_bytes);
        jpegscan_scanner_destroy(scanner);
        return 1;
    }
    jpegscan_scanner_destroy(scanner);
    return 0;
}

static void usage(const char *program) {
    fprintf(stderr,
            "usage: %s [--bytes N] [--chunk-size N] [--repeats N] "
            "[--require-mb-s N]\n",
            program);
}

int main(int argc, char **argv) {
    uint64_t total_bytes = UINT64_C(268435456);
    size_t chunk_size = 65536;
    int repeats = 5;
    double require_mb_s = 0.0;
    Buffer prefix = {0};
    uint8_t *chunk_buffer;
    double best_seconds = 1e9;
    double best_mb_s = 0.0;
    size_t heap_bytes = 0;
    uint64_t escape_count = 0;
    uint64_t restart_count = 0;
    uint64_t expected_escapes;
    uint64_t expected_restarts;
    int index;
    int run;

    for (index = 1; index < argc; ++index) {
        const char *argument = argv[index];
        if (strcmp(argument, "--bytes") == 0 && index + 1 < argc) {
            total_bytes = strtoull(argv[++index], NULL, 10);
        } else if (strcmp(argument, "--chunk-size") == 0 && index + 1 < argc) {
            chunk_size = (size_t)strtoull(argv[++index], NULL, 10);
        } else if (strcmp(argument, "--repeats") == 0 && index + 1 < argc) {
            repeats = atoi(argv[++index]);
        } else if (strcmp(argument, "--require-mb-s") == 0 && index + 1 < argc) {
            require_mb_s = atof(argv[++index]);
        } else if (strcmp(argument, "-h") == 0 ||
                   strcmp(argument, "--help") == 0) {
            usage(argv[0]);
            return 0;
        } else {
            usage(argv[0]);
            return 2;
        }
    }
    if (total_bytes < 1024 || chunk_size == 0 || chunk_size > 64u * 1024u * 1024 ||
        repeats < 1) {
        usage(argv[0]);
        return 2;
    }

    build_prefix(&prefix);
    if (total_bytes <= prefix.length + 2) {
        fprintf(stderr, "--bytes is too small for prefix and EOI\n");
        return 2;
    }
    chunk_buffer = malloc(chunk_size);
    if (chunk_buffer == NULL) {
        fprintf(stderr, "chunk allocation failed\n");
        return 2;
    }

    uint64_t entropy_length = total_bytes - prefix.length - 2;
    expected_escapes = count_positions(4096, ESCAPE_INTERVAL, entropy_length);
    expected_restarts = count_positions(8192, RESTART_INTERVAL, entropy_length);

    for (run = 0; run < repeats; ++run) {
        double elapsed;
        size_t run_heap = 0;
        uint64_t run_escapes = 0;
        uint64_t run_restarts = 0;
        if (run_once(total_bytes, chunk_size, prefix.data, prefix.length,
                     chunk_buffer, &elapsed, &run_heap, &run_escapes,
                     &run_restarts) != 0) {
            free(chunk_buffer);
            free(prefix.data);
            return 1;
        }
        if (run_escapes != expected_escapes ||
            run_restarts != expected_restarts) {
            fprintf(stderr,
                    "marker count mismatch: escapes %" PRIu64 "/%" PRIu64
                    " restarts %" PRIu64 "/%" PRIu64 "\n",
                    run_escapes, expected_escapes, run_restarts,
                    expected_restarts);
            free(chunk_buffer);
            free(prefix.data);
            return 1;
        }
        if (elapsed < best_seconds) {
            best_seconds = elapsed;
            best_mb_s = (double)total_bytes / 1000000.0 / elapsed;
        }
        heap_bytes = run_heap;
        escape_count = run_escapes;
        restart_count = run_restarts;
        printf("run %d: %.3f s, %.1f MB/s (%.1f MiB/s), heap=%zu bytes\n",
               run + 1, elapsed,
               (double)total_bytes / 1000000.0 / elapsed,
               (double)total_bytes / (1024.0 * 1024.0) / elapsed,
               run_heap);
    }

    printf("BENCHMARK_JSON {\"bytes\":%" PRIu64 ",\"chunk_size\":%zu,"
           "\"repeats\":%d,\"best_seconds\":%.6f,\"best_mb_s\":%.2f,"
           "\"best_mib_s\":%.2f,\"heap_bytes\":%zu,"
           "\"escape_count\":%" PRIu64 ",\"restart_count\":%" PRIu64 ","
           "\"workspace_limit_bytes\":1048576,"
           "\"require_mb_s\":%.2f,\"passed\":%s}\n",
           total_bytes, chunk_size, repeats, best_seconds, best_mb_s,
           (double)total_bytes / (1024.0 * 1024.0) / best_seconds,
           heap_bytes, escape_count, restart_count, require_mb_s,
           require_mb_s <= 0.0 || best_mb_s >= require_mb_s ? "true" : "false");

    free(chunk_buffer);
    free(prefix.data);
    if (require_mb_s > 0.0 && best_mb_s < require_mb_s) {
        fprintf(stderr, "throughput gate failed: %.2f < %.2f MB/s\n",
                best_mb_s, require_mb_s);
        return 1;
    }
    return 0;
}
