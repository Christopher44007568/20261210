#define _POSIX_C_SOURCE 200809L

#include "iutf8.h"
#include "iutf8_nfc.h"

#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CLI_OUTPUT_BUFFER_SIZE 65536U

typedef struct cli_options {
    const char *command;
    const char *input_path;
    const char *output_path;
    const char *report_path;
    int chunk_size;
    int random_mode;
    int random_max;
    uint64_t random_seed;
    int bom_policy;
    int normalize_nfc;
    uint64_t bench_bytes;
    int bench_runs;
    const char *bench_mode;
} cli_options;

typedef struct cli_error_record {
    uint64_t offset;
    uint64_t end;
    uint64_t detected_offset;
    uint32_t code;
    uint8_t bytes[4];
    uint8_t byte_len;
} cli_error_record;

typedef struct cli_session {
    FILE *payload;
    iutf8_nfc *nfc;
    uint8_t output_buffer[CLI_OUTPUT_BUFFER_SIZE];
    size_t output_buffer_length;
    uint64_t input_bytes;
    uint64_t codepoint_count;
    uint64_t bom_count;
    uint64_t error_count;
    uint64_t output_bytes;
    cli_error_record *errors;
    size_t error_capacity;
    int json_events;
    int had_error;
} cli_session;

static void print_usage(FILE *stream) {
    fputs("Usage:\n", stream);
    fputs("  iutf8 events [--chunk N|--random-seed S] [--bom strip|pass] INPUT\n", stream);
    fputs("  iutf8 decode [--chunk N|--random-seed S] [--bom strip|pass] "
          "[--normalize none|nfc] [-o OUTPUT] [--report REPORT.json] INPUT\n", stream);
    fputs("  iutf8 bench [--bytes N] [--runs K] [--mode decode|nfc] [--chunk N]\n", stream);
}

static int parse_bom(const char *value, int *policy) {
    if (strcmp(value, "strip") == 0 || strcmp(value, "strip-first") == 0) {
        *policy = IUTF8_BOM_STRIP_FIRST;
        return 0;
    }
    if (strcmp(value, "pass") == 0 || strcmp(value, "pass-first") == 0) {
        *policy = IUTF8_BOM_PASS_FIRST;
        return 0;
    }
    return -1;
}

static uint64_t parse_size(const char *value) {
    char *end = NULL;
    unsigned long long parsed = strtoull(value, &end, 10);
    if (end == value || *end != '\0') {
        return UINT64_MAX;
    }
    return (uint64_t)parsed;
}

static int parse_args(int argc, char **argv, cli_options *options) {
    memset(options, 0, sizeof(*options));
    options->chunk_size = 65536;
    options->random_max = 64;
    options->random_seed = 20261210ULL;
    options->bom_policy = IUTF8_BOM_STRIP_FIRST;
    options->normalize_nfc = 0;
    options->bench_bytes = 64ULL * 1024ULL * 1024ULL;
    options->bench_runs = 5;
    options->bench_mode = "decode";

    if (argc < 2) {
        print_usage(stderr);
        return -1;
    }
    options->command = argv[1];
    if (strcmp(options->command, "events") != 0 &&
        strcmp(options->command, "decode") != 0 &&
        strcmp(options->command, "bench") != 0 &&
        strcmp(options->command, "--help") != 0 &&
        strcmp(options->command, "-h") != 0) {
        fprintf(stderr, "unknown command: %s\n", options->command);
        print_usage(stderr);
        return -1;
    }
    if (strcmp(options->command, "--help") == 0 ||
        strcmp(options->command, "-h") == 0) {
        print_usage(stdout);
        return 1;
    }

    for (int index = 2; index < argc; ++index) {
        const char *argument = argv[index];
        const char *value = NULL;
        if (strcmp(argument, "--chunk") == 0 || strcmp(argument, "-c") == 0 ||
            strcmp(argument, "--random-max") == 0 ||
            strcmp(argument, "--random-seed") == 0 ||
            strcmp(argument, "--bom") == 0 ||
            strcmp(argument, "--normalize") == 0 ||
            strcmp(argument, "--output") == 0 ||
            strcmp(argument, "-o") == 0 ||
            strcmp(argument, "--report") == 0 ||
            strcmp(argument, "--bytes") == 0 ||
            strcmp(argument, "--runs") == 0 ||
            strcmp(argument, "--mode") == 0 ||
            strcmp(argument, "--seed") == 0) {
            if (index + 1 >= argc) {
                fprintf(stderr, "missing value for %s\n", argument);
                return -1;
            }
            value = argv[++index];
        }

        if (strcmp(argument, "--chunk") == 0 || strcmp(argument, "-c") == 0) {
            uint64_t parsed = parse_size(value);
            if (parsed == UINT64_MAX || parsed > 1024U * 1024U * 1024U) {
                fprintf(stderr, "invalid chunk size: %s\n", value);
                return -1;
            }
            options->chunk_size = (int)parsed;
        } else if (strcmp(argument, "--random-seed") == 0 ||
                   strcmp(argument, "--seed") == 0) {
            options->random_mode = 1;
            options->random_seed = parse_size(value);
            if (options->random_seed == UINT64_MAX) {
                fprintf(stderr, "invalid seed: %s\n", value);
                return -1;
            }
        } else if (strcmp(argument, "--random-max") == 0) {
            uint64_t parsed = parse_size(value);
            if (parsed == UINT64_MAX || parsed == 0 || parsed > 1024U * 1024U) {
                fprintf(stderr, "invalid random max: %s\n", value);
                return -1;
            }
            options->random_max = (int)parsed;
        } else if (strcmp(argument, "--bom") == 0) {
            if (parse_bom(value, &options->bom_policy) != 0) {
                fprintf(stderr, "invalid BOM policy: %s\n", value);
                return -1;
            }
        } else if (strcmp(argument, "--normalize") == 0) {
            if (strcmp(value, "none") == 0) {
                options->normalize_nfc = 0;
            } else if (strcmp(value, "nfc") == 0) {
                options->normalize_nfc = 1;
            } else {
                fprintf(stderr, "invalid normalization: %s\n", value);
                return -1;
            }
        } else if (strcmp(argument, "--output") == 0 || strcmp(argument, "-o") == 0) {
            options->output_path = value;
        } else if (strcmp(argument, "--report") == 0) {
            options->report_path = value;
        } else if (strcmp(argument, "--bytes") == 0) {
            options->bench_bytes = parse_size(value);
            if (options->bench_bytes == UINT64_MAX || options->bench_bytes == 0) {
                fprintf(stderr, "invalid byte count: %s\n", value);
                return -1;
            }
        } else if (strcmp(argument, "--runs") == 0) {
            uint64_t parsed = parse_size(value);
            if (parsed == UINT64_MAX || parsed == 0 || parsed > 100) {
                fprintf(stderr, "invalid run count: %s\n", value);
                return -1;
            }
            options->bench_runs = (int)parsed;
        } else if (strcmp(argument, "--mode") == 0) {
            options->bench_mode = value;
            if (strcmp(value, "decode") != 0 && strcmp(value, "nfc") != 0) {
                fprintf(stderr, "invalid bench mode: %s\n", value);
                return -1;
            }
        } else if (argument[0] == '-') {
            fprintf(stderr, "unknown option: %s\n", argument);
            return -1;
        } else if (options->input_path == NULL) {
            options->input_path = argument;
        } else {
            fprintf(stderr, "unexpected positional argument: %s\n", argument);
            return -1;
        }
    }

    if ((strcmp(options->command, "events") == 0 ||
         strcmp(options->command, "decode") == 0) &&
        options->input_path == NULL) {
        fprintf(stderr, "missing INPUT\n");
        print_usage(stderr);
        return -1;
    }
    return 0;
}

static int flush_output_buffer(cli_session *session) {
    if (session->output_buffer_length == 0) {
        return IUTF8_OK;
    }
    size_t length = session->output_buffer_length;
    size_t written = fwrite(session->output_buffer, 1,
                           length, session->payload);
    session->output_bytes += written;
    session->output_buffer_length = 0;
    return written == length ? IUTF8_OK
                                                     : IUTF8_ERR_CALLBACK;
}

static int write_output_bytes(void *user_data, const uint8_t *data,
                              size_t length) {
    cli_session *session = user_data;
    if (length > sizeof(session->output_buffer)) {
        int result = flush_output_buffer(session);
        if (result != IUTF8_OK) {
            return result;
        }
        size_t written = fwrite(data, 1, length, session->payload);
        session->output_bytes += written;
        return written == length ? IUTF8_OK : IUTF8_ERR_CALLBACK;
    }
    if (session->output_buffer_length + length > sizeof(session->output_buffer)) {
        int result = flush_output_buffer(session);
        if (result != IUTF8_OK) {
            return result;
        }
    }
    memcpy(session->output_buffer + session->output_buffer_length, data, length);
    session->output_buffer_length += length;
    return IUTF8_OK;
}

static void record_error(cli_session *session, const iutf8_event *event) {
    size_t index = session->error_count;
    if (index == session->error_capacity) {
        size_t new_capacity = session->error_capacity == 0 ? 64
                                                          : session->error_capacity * 2;
        cli_error_record *records =
            realloc(session->errors, new_capacity * sizeof(*records));
        if (records == NULL) {
            return;
        }
        session->errors = records;
        session->error_capacity = new_capacity;
    }
    cli_error_record *record = &session->errors[index];
    memset(record, 0, sizeof(*record));
    record->offset = event->offset;
    record->end = event->end;
    record->detected_offset = event->detected_offset;
    record->code = event->error_code;
    record->byte_len = event->byte_len;
    memcpy(record->bytes, event->bytes, event->byte_len);
    session->error_count = index + 1;
    session->had_error = 1;
}

static int cli_report_event(void *user_data, const iutf8_event *event) {
    cli_session *session = user_data;
    if (event->type == IUTF8_EVENT_CODEPOINT) {
        session->codepoint_count++;
    } else if (event->type == IUTF8_EVENT_BOM) {
        session->bom_count++;
    } else if (event->type == IUTF8_EVENT_ERROR) {
        record_error(session, event);
    }
    return IUTF8_OK;
}

static int cli_raw_event(void *user_data, const iutf8_event *event) {
    int result = cli_report_event(user_data, event);
    if (result != IUTF8_OK) {
        return result;
    }
    cli_session *session = user_data;
    if (event->type != IUTF8_EVENT_CODEPOINT) {
        return IUTF8_OK;
    }
    uint8_t encoded[4];
    size_t length = iutf8_utf8_encode(event->codepoint, encoded);
    return write_output_bytes(session, encoded, length);
}

static void print_hex_bytes(FILE *stream, const uint8_t *bytes, size_t length) {
    for (size_t index = 0; index < length; ++index) {
        if (index != 0) {
            fputc(' ', stream);
        }
        fprintf(stream, "%02x", bytes[index]);
    }
}

static int cli_json_event(void *user_data, const iutf8_event *event) {
    FILE *stream = user_data;
    if (event->type == IUTF8_EVENT_CODEPOINT) {
        fprintf(stream,
                "{\"type\":\"codepoint\",\"offset\":%" PRIu64
                ",\"end\":%" PRIu64 ",\"cp\":%u}\n",
                event->offset, event->end, event->codepoint);
    } else if (event->type == IUTF8_EVENT_BOM) {
        fprintf(stream,
                "{\"type\":\"bom\",\"offset\":%" PRIu64 ",\"end\":%" PRIu64
                ",\"cp\":65279}\n",
                event->offset, event->end);
    } else {
        fprintf(stream,
                "{\"type\":\"error\",\"offset\":%" PRIu64 ",\"end\":%" PRIu64
                ",\"detected_offset\":%" PRIu64 ",\"code\":\"%s\",\"bytes\":\"",
                event->offset, event->end, event->detected_offset,
                iutf8_error_name(event->error_code));
        print_hex_bytes(stream, event->bytes, event->byte_len);
        fputs("\"}\n", stream);
    }
    return ferror(stream) ? IUTF8_ERR_CALLBACK : IUTF8_OK;
}

static void json_escape(FILE *stream, const char *value) {
    fputc('"', stream);
    for (const unsigned char *pointer = (const unsigned char *)value;
         *pointer != '\0'; ++pointer) {
        switch (*pointer) {
        case '"': fputs("\\\"", stream); break;
        case '\\': fputs("\\\\", stream); break;
        case '\n': fputs("\\n", stream); break;
        case '\r': fputs("\\r", stream); break;
        case '\t': fputs("\\t", stream); break;
        default:
            if (*pointer < 0x20) {
                fprintf(stream, "\\u%04x", *pointer);
            } else {
                fputc(*pointer, stream);
            }
        }
    }
    fputc('"', stream);
}

static int write_report(const cli_options *options, const cli_session *session) {
    if (options->report_path == NULL) {
        return IUTF8_OK;
    }
    FILE *report = fopen(options->report_path, "wb");
    if (report == NULL) {
        fprintf(stderr, "cannot open report %s: %s\n", options->report_path,
                strerror(errno));
        return IUTF8_ERR_ARGUMENT;
    }
    fputs("{\n", report);
    fputs("  \"command\":\"decode\",\n", report);
    fputs("  \"input\":", report);
    json_escape(report, options->input_path ? options->input_path : "-");
    fprintf(report, ",\n  \"bom_policy\":\"%s\",\n",
            options->bom_policy == IUTF8_BOM_PASS_FIRST ? "pass-first"
                                                         : "strip-first");
    fprintf(report, "  \"normalize\":\"%s\",\n",
            options->normalize_nfc ? "nfc" : "none");
    fprintf(report, "  \"chunk_size\":%d,\n", options->chunk_size);
    fprintf(report, "  \"random_mode\":%s,\n", options->random_mode ? "true" : "false");
    fprintf(report, "  \"random_seed\":%" PRIu64 ",\n", options->random_seed);
    fprintf(report, "  \"input_bytes\":%" PRIu64 ",\n", session->input_bytes);
    fprintf(report, "  \"codepoint_count\":%" PRIu64 ",\n",
            session->codepoint_count);
    fprintf(report, "  \"bom_count\":%" PRIu64 ",\n", session->bom_count);
    fprintf(report, "  \"error_count\":%" PRIu64 ",\n", session->error_count);
    fprintf(report, "  \"output_bytes\":%" PRIu64 ",\n", session->output_bytes);
    fputs("  \"errors\":[", report);
    for (size_t index = 0; index < session->error_count; ++index) {
        const cli_error_record *error = &session->errors[index];
        if (index != 0) {
            fputc(',', report);
        }
        fprintf(report,
                "\n    {\"offset\":%" PRIu64 ",\"end\":%" PRIu64
                ",\"detected_offset\":%" PRIu64 ",\"code\":\"%s\",\"bytes\":\"",
                error->offset, error->end, error->detected_offset,
                iutf8_error_name(error->code));
        print_hex_bytes(report, error->bytes, error->byte_len);
        fputc('"', report);
        fputc('}', report);
    }
    if (session->error_count != 0) {
        fputs("\n  ],\n", report);
    } else {
        fputs("],\n", report);
    }
    fputs("  \"status\":\"", report);
    fputs(session->had_error ? "recovered-errors" : "ok", report);
    fputs("\"\n}\n", report);
    if (fclose(report) != 0) {
        fprintf(stderr, "cannot write report %s: %s\n", options->report_path,
                strerror(errno));
        return IUTF8_ERR_CALLBACK;
    }
    return IUTF8_OK;
}

static uint64_t xorshift64(uint64_t *state) {
    uint64_t value = *state;
    if (value == 0) {
        value = 0x9E3779B97F4A7C15ULL;
    }
    value ^= value << 13;
    value ^= value >> 7;
    value ^= value << 17;
    *state = value;
    return value;
}

static uint8_t *read_all_file(FILE *file, size_t *length_out) {
    size_t capacity = 65536;
    size_t length = 0;
    uint8_t *buffer = malloc(capacity);
    if (buffer == NULL) {
        return NULL;
    }
    for (;;) {
        if (length == capacity) {
            size_t new_capacity = capacity * 2;
            uint8_t *new_buffer = realloc(buffer, new_capacity);
            if (new_buffer == NULL) {
                free(buffer);
                return NULL;
            }
            buffer = new_buffer;
            capacity = new_capacity;
        }
        size_t read_count = fread(buffer + length, 1, capacity - length, file);
        length += read_count;
        if (read_count == 0) {
            break;
        }
    }
    *length_out = length;
    return buffer;
}

static int run_events_command(const cli_options *options) {
    FILE *input = strcmp(options->input_path, "-") == 0
                       ? stdin
                       : fopen(options->input_path, "rb");
    if (input == NULL) {
        fprintf(stderr, "cannot open %s: %s\n", options->input_path,
                strerror(errno));
        return 2;
    }

    iutf8_decoder decoder;
    iutf8_decoder_init(&decoder, options->bom_policy);
    uint64_t random_state = options->random_seed;
    int status = IUTF8_OK;

    if (options->chunk_size == 0 && !options->random_mode) {
        size_t length = 0;
        uint8_t *buffer = read_all_file(input, &length);
        if (buffer == NULL) {
            fprintf(stderr, "out of memory reading %s\n", options->input_path);
            status = IUTF8_ERR_NFC;
        } else {
            status = iutf8_decoder_feed(&decoder, buffer, length, cli_json_event,
                                        stdout);
            free(buffer);
        }
    } else {
        size_t capacity = options->random_mode ? (size_t)options->random_max
                                               : (size_t)options->chunk_size;
        uint8_t *buffer = malloc(capacity);
        if (buffer == NULL) {
            status = IUTF8_ERR_NFC;
        } else {
            while (status == IUTF8_OK && !feof(input)) {
                size_t wanted = options->random_mode
                                    ? 1U + (size_t)(xorshift64(&random_state) %
                                                    (uint64_t)options->random_max)
                                    : capacity;
                size_t read_count = fread(buffer, 1, wanted, input);
                if (read_count == 0) {
                    if (ferror(input)) {
                        status = IUTF8_ERR_CALLBACK;
                    }
                    break;
                }
                status = iutf8_decoder_feed(&decoder, buffer, read_count,
                                            cli_json_event, stdout);
            }
            free(buffer);
        }
    }

    if (status == IUTF8_OK) {
        status = iutf8_decoder_finish(&decoder, cli_json_event, stdout);
    }
    if (input != stdin) {
        fclose(input);
    }
    if (status != IUTF8_OK) {
        return 3;
    }
    return 0;
}

static int run_decode_command(const cli_options *options) {
    FILE *input = strcmp(options->input_path, "-") == 0
                       ? stdin
                       : fopen(options->input_path, "rb");
    if (input == NULL) {
        fprintf(stderr, "cannot open %s: %s\n", options->input_path,
                strerror(errno));
        return 2;
    }

    cli_session session;
    memset(&session, 0, sizeof(session));
    session.payload = options->output_path == NULL ||
                              strcmp(options->output_path, "-") == 0
                          ? stdout
                          : fopen(options->output_path, "wb");
    if (session.payload == NULL) {
        fprintf(stderr, "cannot open output %s: %s\n", options->output_path,
                strerror(errno));
        if (input != stdin) {
            fclose(input);
        }
        return 2;
    }

    iutf8_nfc_options nfc_options;
    memset(&nfc_options, 0, sizeof(nfc_options));
    nfc_options.event_callback = cli_report_event;
    nfc_options.event_user_data = &session;
    nfc_options.output_callback = write_output_bytes;
    nfc_options.output_user_data = &session;

    iutf8_event_callback decoder_callback = cli_raw_event;
    void *decoder_context = &session;
    if (options->normalize_nfc) {
        int result = iutf8_nfc_create(&nfc_options, &session.nfc);
        if (result != IUTF8_OK) {
            fprintf(stderr, "NFC backend unavailable: %d\n", result);
            fclose(session.payload);
            if (options->output_path != NULL &&
                strcmp(options->output_path, "-") != 0) {
                remove(options->output_path);
            }
            if (input != stdin) {
                fclose(input);
            }
            return 5;
        }
        decoder_callback = iutf8_nfc_event_callback(session.nfc);
        decoder_context = session.nfc;
    }

    iutf8_decoder decoder;
    iutf8_decoder_init(&decoder, options->bom_policy);
    uint64_t random_state = options->random_seed;
    int status = IUTF8_OK;

    if (options->chunk_size == 0 && !options->random_mode) {
        size_t length = 0;
        uint8_t *buffer = read_all_file(input, &length);
        if (buffer == NULL) {
            status = IUTF8_ERR_NFC;
        } else {
            session.input_bytes += length;
            status = iutf8_decoder_feed(&decoder, buffer, length,
                                        decoder_callback, decoder_context);
            free(buffer);
            if (status == IUTF8_OK && session.nfc != NULL) {
                status = iutf8_nfc_pump(session.nfc, 0);
            }
        }
    } else {
        size_t capacity = options->random_mode ? (size_t)options->random_max
                                               : (size_t)options->chunk_size;
        uint8_t *buffer = malloc(capacity);
        if (buffer == NULL) {
            status = IUTF8_ERR_NFC;
        } else {
            while (status == IUTF8_OK && !feof(input)) {
                size_t wanted = options->random_mode
                                    ? 1U + (size_t)(xorshift64(&random_state) %
                                                    (uint64_t)options->random_max)
                                    : capacity;
                size_t read_count = fread(buffer, 1, wanted, input);
                if (read_count == 0) {
                    if (ferror(input)) {
                        status = IUTF8_ERR_CALLBACK;
                    }
                    break;
                }
                session.input_bytes += read_count;
                status = iutf8_decoder_feed(&decoder, buffer, read_count,
                                            decoder_callback, decoder_context);
                if (status == IUTF8_OK && session.nfc != NULL) {
                    status = iutf8_nfc_pump(session.nfc, 0);
                }
            }
            free(buffer);
        }
    }

    if (status == IUTF8_OK) {
        status = iutf8_decoder_finish(&decoder, decoder_callback,
                                      decoder_context);
    }
    if (status == IUTF8_OK && session.nfc != NULL) {
        status = iutf8_nfc_finish(session.nfc);
    }
    if (status == IUTF8_OK) {
        status = flush_output_buffer(&session);
    }

    int report_status = write_report(options, &session);
    if (status == IUTF8_OK) {
        status = report_status;
    }

    if (session.payload != stdout) {
        if (fclose(session.payload) != 0 && status == IUTF8_OK) {
            status = IUTF8_ERR_CALLBACK;
        }
    } else {
        fflush(session.payload);
    }
    iutf8_nfc_destroy(session.nfc);
    free(session.errors);
    if (input != stdin) {
        fclose(input);
    }

    if (status != IUTF8_OK) {
        return 3;
    }
    return session.had_error ? 1 : 0;
}

typedef struct bench_context {
    uint64_t codepoints;
    uint64_t errors;
    volatile uint64_t checksum;
    uint64_t output_bytes;
} bench_context;

static int bench_event_callback(void *user_data, const iutf8_event *event) {
    bench_context *context = user_data;
    if (event->type == IUTF8_EVENT_CODEPOINT) {
        context->codepoints++;
        context->checksum += event->codepoint;
    } else if (event->type == IUTF8_EVENT_ERROR) {
        context->errors++;
        context->checksum += event->offset;
    }
    return IUTF8_OK;
}

static int bench_output_callback(void *user_data, const uint8_t *data,
                                 size_t length) {
    bench_context *context = user_data;
    context->output_bytes += length;
    uint64_t checksum = context->checksum;
    for (size_t index = 0; index < length; index += 37) {
        checksum = checksum * 131U + data[index];
    }
    context->checksum = checksum;
    return IUTF8_OK;
}

static double monotonic_seconds(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (double)now.tv_sec + (double)now.tv_nsec / 1000000000.0;
}

static uint8_t *build_benchmark_workload(uint64_t bytes) {
    static const char pattern[] =
        "The quick brown fox jumps over the lazy dog. 0123456789; "
        "Caf\u00e9 r\u00e9sum\u00e9 na\u00efve \u00fcber facade; "
        "e\xCC\x81 e\xCC\x80 o\xCC\x82 A\xCC\x88 u\xCC\x88 "
        "αβγδεζηθικλμνξοπρστυφχψω; "
        "中文测试：增量 UTF-8 解码器，码点边界、错误偏移与 NFC 规范化稳定。"
        "한글 최종 규칙: 가나다라마바사아자차카타파하; "
        "😀🚀🎉🧑\xE2\x80\x8D💻 🌍; "
        "少量 malformed marker: \xFF\x80\xED\xA0\x80\xE0\x80\x80; "
        "end of pattern.\n";
    size_t pattern_length = strlen(pattern);
    uint8_t *workload = malloc((size_t)bytes);
    if (workload == NULL) {
        return NULL;
    }
    for (uint64_t offset = 0; offset < bytes; offset += pattern_length) {
        size_t copy_length = pattern_length;
        if (offset + copy_length > bytes) {
            copy_length = (size_t)(bytes - offset);
        }
        memcpy(workload + offset, pattern, copy_length);
    }
    return workload;
}

static int run_bench_command(const cli_options *options) {
    int use_nfc = strcmp(options->bench_mode, "nfc") == 0;
    uint8_t *workload = build_benchmark_workload(options->bench_bytes);
    if (workload == NULL) {
        fprintf(stderr, "out of memory for benchmark workload\n");
        return 2;
    }

    double best_seconds = INFINITY;
    double rates[100];
    int run_count = options->bench_runs;
    bench_context final_context;
    memset(&final_context, 0, sizeof(final_context));

    for (int run = 0; run < run_count; ++run) {
        bench_context context;
        memset(&context, 0, sizeof(context));
        iutf8_decoder decoder;
        iutf8_decoder_init(&decoder, IUTF8_BOM_STRIP_FIRST);
        iutf8_nfc *nfc = NULL;
        iutf8_nfc_options nfc_options;
        memset(&nfc_options, 0, sizeof(nfc_options));
        nfc_options.event_callback = bench_event_callback;
        nfc_options.event_user_data = &context;
        nfc_options.output_callback = bench_output_callback;
        nfc_options.output_user_data = &context;

        iutf8_event_callback callback = bench_event_callback;
        void *callback_context = &context;
        if (use_nfc) {
            int result = iutf8_nfc_create(&nfc_options, &nfc);
            if (result != IUTF8_OK) {
                fprintf(stderr, "NFC backend unavailable: %d\n", result);
                free(workload);
                return 5;
            }
            callback = iutf8_nfc_event_callback(nfc);
            callback_context = nfc;
        }

        size_t slice = options->chunk_size > 0 ? (size_t)options->chunk_size
                                               : (size_t)options->bench_bytes;
        if (slice > options->bench_bytes) {
            slice = (size_t)options->bench_bytes;
        }
        double start = monotonic_seconds();
        for (uint64_t offset = 0; offset < options->bench_bytes;
             offset += slice) {
            size_t length = (size_t)(options->bench_bytes - offset);
            if (length > slice) {
                length = slice;
            }
            int result = iutf8_decoder_feed(&decoder, workload + offset, length,
                                            callback, callback_context);
            if (result != IUTF8_OK) {
                fprintf(stderr, "benchmark feed failed: %d\n", result);
                iutf8_nfc_destroy(nfc);
                free(workload);
                return 3;
            }
            if (nfc != NULL) {
                result = iutf8_nfc_pump(nfc, 0);
                if (result != IUTF8_OK) {
                    fprintf(stderr, "benchmark nfc pump failed: %d\n", result);
                    iutf8_nfc_destroy(nfc);
                    free(workload);
                    return 3;
                }
            }
        }
        int result = iutf8_decoder_finish(&decoder, callback, callback_context);
        if (result == IUTF8_OK && nfc != NULL) {
            result = iutf8_nfc_finish(nfc);
        }
        double elapsed = monotonic_seconds() - start;
        if (result != IUTF8_OK) {
            fprintf(stderr, "benchmark finish failed: %d\n", result);
            iutf8_nfc_destroy(nfc);
            free(workload);
            return 3;
        }
        rates[run] = (double)options->bench_bytes / elapsed / (1024.0 * 1024.0);
        if (elapsed < best_seconds) {
            best_seconds = elapsed;
            final_context = context;
        }
        iutf8_nfc_destroy(nfc);
    }
    free(workload);

    double best_rate = (double)options->bench_bytes / best_seconds /
                       (1024.0 * 1024.0);
    double sum = 0.0;
    for (int run = 0; run < run_count; ++run) {
        sum += rates[run];
    }
    double average_rate = sum / run_count;

    printf("{\"mode\":\"%s\",\"bytes\":%" PRIu64 ",\"runs\":%d,"
           "\"best_seconds\":%.9f,\"best_mib_per_s\":%.3f,"
           "\"average_mib_per_s\":%.3f,\"codepoints\":%" PRIu64
           ",\"errors\":%" PRIu64 ",\"output_bytes\":%" PRIu64
           ",\"checksum\":%" PRIu64 ",\"decoder_state_bytes\":%zu,"
           "\"nfc_state_bytes\":%zu}\n",
           options->bench_mode, options->bench_bytes, run_count, best_seconds,
           best_rate, average_rate, final_context.codepoints,
           final_context.errors, final_context.output_bytes,
           (uint64_t)final_context.checksum, sizeof(iutf8_decoder),
           iutf8_nfc_context_size());
    return 0;
}

int main(int argc, char **argv) {
    cli_options options;
    int parsed = parse_args(argc, argv, &options);
    if (parsed < 0) {
        return 2;
    }
    if (parsed == 1) {
        return 0;
    }
    if (strcmp(options.command, "events") == 0) {
        return run_events_command(&options);
    }
    if (strcmp(options.command, "decode") == 0) {
        return run_decode_command(&options);
    }
    return run_bench_command(&options);
}
