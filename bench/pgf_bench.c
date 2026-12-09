#include "pgframe/pgframe.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define BLOCK_SIZE (UINT64_C(1) << 20)
#define THROUGHPUT_THRESHOLD_MBPS 400.0

static double monotonic_seconds(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        return -1.0;
    }
    return (double)now.tv_sec + (double)now.tv_nsec / 1000000000.0;
}

static void put_be32(uint8_t *bytes, uint32_t value) {
    bytes[0] = (uint8_t)(value >> 24);
    bytes[1] = (uint8_t)(value >> 16);
    bytes[2] = (uint8_t)(value >> 8);
    bytes[3] = (uint8_t)value;
}

typedef struct bench_sink {
    uint64_t payload_bytes;
    uint64_t byte_sum;
} BenchSink;

static void bench_payload_callback(pgf_session *session,
                                   const pgf_frame_info *frame,
                                   const uint8_t *data, size_t length,
                                   void *user) {
    (void)session;
    (void)frame;
    BenchSink *sink = user;
    sink->payload_bytes += length;
    for (size_t index = 0; index < length; ++index) {
        sink->byte_sum += data[index];
    }
}

static void print_usage(const char *program) {
    printf("Usage: %s [--bytes N] [--chunk N] [--runs N] [--report PATH]\n",
           program);
}

int main(int argc, char **argv) {
    uint64_t target_bytes = UINT64_C(256) * BLOCK_SIZE;
    size_t feed_chunk = 65536;
    int runs = 3;
    const char *report_path = NULL;

    for (int index = 1; index < argc; ++index) {
        if (strcmp(argv[index], "--bytes") == 0 && index + 1 < argc) {
            target_bytes = strtoull(argv[++index], NULL, 10);
        } else if (strcmp(argv[index], "--chunk") == 0 && index + 1 < argc) {
            feed_chunk = (size_t)strtoull(argv[++index], NULL, 10);
        } else if (strcmp(argv[index], "--runs") == 0 && index + 1 < argc) {
            runs = atoi(argv[++index]);
        } else if (strcmp(argv[index], "--report") == 0 && index + 1 < argc) {
            report_path = argv[++index];
        } else if (strcmp(argv[index], "--help") == 0 ||
                   strcmp(argv[index], "-h") == 0) {
            print_usage(argv[0]);
            return 0;
        } else {
            fprintf(stderr, "unknown or incomplete argument: %s\n",
                    argv[index]);
            print_usage(argv[0]);
            return 2;
        }
    }

    if (feed_chunk == 0) {
        feed_chunk = 65536;
    }
    if (runs <= 0) {
        runs = 3;
    }

    uint64_t block_count = target_bytes / BLOCK_SIZE;
    if (block_count == 0) {
        block_count = 1;
    }
    uint64_t processed_bytes = block_count * BLOCK_SIZE;

    uint8_t *block = malloc((size_t)BLOCK_SIZE);
    if (block == NULL) {
        fprintf(stderr, "out of memory for benchmark block\n");
        return 2;
    }
    block[0] = 'd';
    put_be32(block + 1, (uint32_t)(BLOCK_SIZE - 1));
    for (size_t offset = 5; offset < BLOCK_SIZE; ++offset) {
        block[offset] = (uint8_t)((offset * 31U + (offset >> 4)) & 0xff);
    }

    double run_mbps[8] = {0};
    double best_mbps = 0.0;
    double run_seconds[8] = {0};
    bool correctness_ok = true;

    printf("pgframe benchmark: %" PRIu64 " bytes/run, chunk=%zu, runs=%d\n",
           processed_bytes, feed_chunk, runs);
    printf("session state size: %zu bytes (limit 65536)\n",
           pgf_session_state_bytes());

    for (int run = 0; run < runs && run < 8; ++run) {
        pgf_session *session = pgf_session_new();
        if (session == NULL) {
            fprintf(stderr, "pgf_session_new failed\n");
            free(block);
            return 2;
        }
        pgf_session_set_client_startup_mode(session, false);
        BenchSink sink = {0};
        pgf_session_set_callbacks(session, NULL, bench_payload_callback,
                                  &sink);

        double start = monotonic_seconds();
        for (uint64_t block_index = 0; block_index < block_count;
             ++block_index) {
            for (size_t offset = 0; offset < BLOCK_SIZE;
                 offset += feed_chunk) {
                size_t take = BLOCK_SIZE - offset;
                if (take > feed_chunk) {
                    take = feed_chunk;
                }
                int status = pgf_session_feed(session, PGF_DIR_CLIENT,
                                               block + offset, take);
                if (status != PGF_OK) {
                    fprintf(stderr, "feed failed: %s (%d)\n",
                            pgf_status_name(status), status);
                    correctness_ok = false;
                    break;
                }
            }
            if (!correctness_ok) {
                break;
            }
        }
        double elapsed = monotonic_seconds() - start;
        run_seconds[run] = elapsed;
        const pgf_state *state = pgf_session_state(session);
        uint64_t expected_payload_bytes =
            processed_bytes - block_count * 5U;
        uint64_t expected_block_sum = 0;
        for (size_t offset = 5; offset < BLOCK_SIZE; ++offset) {
            expected_block_sum += block[offset];
        }
        if (state->client.frames != block_count ||
            state->client.payload_bytes != expected_payload_bytes ||
            sink.payload_bytes != expected_payload_bytes ||
            sink.byte_sum != block_count * expected_block_sum) {
            fprintf(stderr,
                    "correctness mismatch: frames=%" PRIu64
                    " expected=%" PRIu64
                    " parser_payload=%" PRIu64
                    " sink_payload=%" PRIu64
                    " checksum=%" PRIu64
                    " expected_checksum=%" PRIu64 "\n",
                    state->client.frames, block_count,
                    state->client.payload_bytes, sink.payload_bytes,
                    sink.byte_sum, block_count * expected_block_sum);
            correctness_ok = false;
        }
        run_mbps[run] = (double)processed_bytes / elapsed / 1000000.0;
        if (run_mbps[run] > best_mbps) {
            best_mbps = run_mbps[run];
        }
        printf("run %d: %.2f MB/s (%.3f s)\n", run + 1, run_mbps[run],
               elapsed);
        pgf_session_free(session);
        if (!correctness_ok) {
            break;
        }
    }

    free(block);

    bool memory_ok = pgf_session_state_bytes() < 65536U;
    bool throughput_ok = best_mbps >= THROUGHPUT_THRESHOLD_MBPS;
    bool passed = correctness_ok && memory_ok && throughput_ok;
    printf("best throughput: %.2f MB/s (gate >= %.1f MB/s)\n", best_mbps,
           THROUGHPUT_THRESHOLD_MBPS);
    printf("per-session state: %zu bytes; memory gate: %s\n",
           pgf_session_state_bytes(), memory_ok ? "PASS" : "FAIL");
    printf("correctness: %s; throughput gate: %s\n",
           correctness_ok ? "PASS" : "FAIL",
           throughput_ok ? "PASS" : "FAIL");

    if (report_path != NULL) {
        FILE *report = fopen(report_path, "w");
        if (report == NULL) {
            perror("fopen report");
            return 2;
        }
        fprintf(report,
                "{\n"
                "  \"component\": \"pgframe\",\n"
                "  \"bytes_per_run\": %" PRIu64 ",\n"
                "  \"block_size\": %llu,\n"
                "  \"feed_chunk\": %zu,\n"
                "  \"runs\": %d,\n"
                "  \"throughput_mbps_runs\": [",
                processed_bytes, (unsigned long long)BLOCK_SIZE, feed_chunk,
                runs);
        for (int run = 0; run < runs && run < 8; ++run) {
            fprintf(report, "%s%.2f", run == 0 ? "" : ", ", run_mbps[run]);
        }
        fprintf(report,
                "],\n"
                "  \"elapsed_seconds_runs\": [");
        for (int run = 0; run < runs && run < 8; ++run) {
            fprintf(report, "%s%.6f", run == 0 ? "" : ", ",
                    run_seconds[run]);
        }
        fprintf(report,
                "],\n"
                "  \"throughput_mbps_best\": %.2f,\n"
                "  \"throughput_threshold_mbps\": %.1f,\n"
                "  \"session_state_bytes\": %zu,\n"
                "  \"session_memory_limit_bytes\": 65536,\n"
                "  \"correctness_passed\": %s,\n"
                "  \"memory_gate_passed\": %s,\n"
                "  \"throughput_gate_passed\": %s,\n"
                "  \"passed\": %s\n"
                "}\n",
                best_mbps, THROUGHPUT_THRESHOLD_MBPS,
                pgf_session_state_bytes(),
                correctness_ok ? "true" : "false",
                memory_ok ? "true" : "false",
                throughput_ok ? "true" : "false",
                passed ? "true" : "false");
        if (fclose(report) != 0) {
            perror("fclose report");
            return 2;
        }
        printf("report written: %s\n", report_path);
    }

    return passed ? 0 : 1;
}
