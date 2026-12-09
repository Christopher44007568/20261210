#include "jpegscan/jpeg_scan.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void print_usage(FILE *out, const char *program) {
    fprintf(out,
            "Usage:\n"
            "  %s scan [--json] [--chunk-size BYTES] [--lenient] "
            "[--counts-only] FILE\n"
            "  %s --version\n\n"
            "FILE may be '-' for standard input.  Default chunk size is 65536.\n",
            program, program);
}

static void print_json_report(const jpegscan_report *report) {
    size_t i;
    size_t j;

    printf("{\n");
    printf("  \"version\": \"%s\",\n", jpegscan_version());
    printf("  \"ok\": %s,\n", report->ok ? "true" : "false");
    printf("  \"status\": \"%s\",\n", jpegscan_status_name(report->status));
    printf("  \"reason\": \"%s\",\n", report->reason);
    printf("  \"error_offset\": %" PRIu64 ",\n", report->error_offset);
    printf("  \"error_end_offset\": %" PRIu64 ",\n", report->error_end_offset);
    printf("  \"bytes_processed\": %" PRIu64 ",\n", report->bytes_processed);
    printf("  \"stream_end\": %" PRIu64 ",\n", report->stream_end);
    printf("  \"soi_offset\": %" PRIu64 ",\n", report->soi_offset);
    printf("  \"eoi_offset\": %" PRIu64 ",\n", report->eoi_offset);
    printf("  \"has_dri\": %s,\n", report->has_dri ? "true" : "false");
    printf("  \"restart_interval\": %u,\n", report->restart_interval);
    printf("  \"dri_offset\": %" PRIu64 ",\n", report->dri_offset);
    printf("  \"has_dnl\": %s,\n", report->has_dnl ? "true" : "false");
    printf("  \"dnl_height\": %u,\n", report->dnl_height);
    printf("  \"dnl_offset\": %" PRIu64 ",\n", report->dnl_offset);

    printf("  \"segments\": [");
    for (i = 0; i < report->segment_count; ++i) {
        const jpegscan_segment *segment = &report->segments[i];
        if (i != 0) {
            printf(",");
        }
        printf("\n    {\"code\":\"FF%02X\",\"marker\":\"FF%02X\","
               "\"run_start_offset\":%" PRIu64 ",\"offset\":%" PRIu64 ","
               "\"length_offset\":%" PRIu64 ",\"declared_length\":%u,"
               "\"payload_length\":%u,\"payload_offset\":%" PRIu64 ","
               "\"end_offset\":%" PRIu64 ",\"standalone\":%s}",
               segment->code, segment->code, segment->run_start_offset,
               segment->offset, segment->length_offset,
               segment->declared_length, segment->payload_length,
               segment->payload_offset, segment->end_offset,
               segment->standalone ? "true" : "false");
    }
    if (report->segment_count != 0) {
        printf("\n  ");
    }
    printf("],\n");

    printf("  \"quantization_tables\": [");
    for (i = 0; i < report->quant_table_count; ++i) {
        const jpegscan_quant_table *table = &report->quant_tables[i];
        if (i != 0) {
            printf(",");
        }
        printf("\n    {\"table_id\":%u,\"precision\":%u,\"value_bytes\":%u,"
               "\"header_offset\":%" PRIu64 ",\"values\":[",
               table->table_id, table->precision, table->value_bytes,
               table->header_offset);
        for (j = 0; j < JPEGSCAN_QUANT_VALUES; ++j) {
            if (j != 0) {
                printf(",");
            }
            printf("%u", table->values[j]);
        }
        printf("]}");
    }
    if (report->quant_table_count != 0) {
        printf("\n  ");
    }
    printf("],\n");

    printf("  \"frames\": [");
    for (i = 0; i < report->frame_count; ++i) {
        const jpegscan_frame *frame = &report->frames[i];
        if (i != 0) {
            printf(",");
        }
        printf("\n    {\"marker_code\":\"FF%02X\",\"precision\":%u,"
               "\"header_width\":%u,\"header_height\":%u,\"width\":%u,"
               "\"height\":%u,\"component_count\":%u,"
               "\"dimensions_resolved\":%s,\"offset\":%" PRIu64 ","
               "\"run_start_offset\":%" PRIu64 ",\"declared_length\":%" PRIu64 ","
               "\"header_end\":%" PRIu64 ",\"dnl_offset\":%" PRIu64 ","
               "\"components\":[",
               frame->marker_code, frame->precision, frame->header_width,
               frame->header_height, frame->width, frame->height,
               frame->component_count,
               frame->dimensions_resolved ? "true" : "false",
               frame->offset, frame->run_start_offset, frame->declared_length,
               frame->header_end, frame->dnl_offset);
        for (j = 0; j < frame->component_count; ++j) {
            const jpegscan_frame_component *component = &frame->components[j];
            if (j != 0) {
                printf(",");
            }
            printf("{\"component_id\":%u,\"horizontal_sampling\":%u,"
                   "\"vertical_sampling\":%u,\"quant_table_id\":%u,"
                   "\"offset\":%" PRIu64 "}",
                   component->component_id, component->horizontal_sampling,
                   component->vertical_sampling, component->quant_table_id,
                   component->offset);
        }
        printf("]}");
    }
    if (report->frame_count != 0) {
        printf("\n  ");
    }
    printf("],\n");

    printf("  \"scans\": [");
    for (i = 0; i < report->scan_count; ++i) {
        const jpegscan_scan *scan = &report->scans[i];
        if (i != 0) {
            printf(",");
        }
        printf("\n    {\"ordinal\":%u,\"marker_code\":\"FF%02X\","
               "\"component_count\":%u,\"spectral_start\":%u,"
               "\"spectral_end\":%u,\"approximation\":%u,"
               "\"sos_offset\":%" PRIu64 ",\"run_start_offset\":%" PRIu64 ","
               "\"declared_length\":%" PRIu64 ",\"header_end\":%" PRIu64 ","
               "\"data_offset\":%" PRIu64 ",\"terminator_offset\":%" PRIu64 ","
               "\"terminator_run_start\":%" PRIu64 ",\"terminator_code\":\"FF%02X\","
               "\"data_end\":%" PRIu64 ",\"raw_data_length\":%" PRIu64 ","
               "\"stuffing_count\":%" PRIu64 ",\"fill_ff_count\":%" PRIu64 ","
               "\"restart_total\":%" PRIu64 ","
               "\"components\":[",
               scan->ordinal, scan->marker_code, scan->component_count,
               scan->spectral_start, scan->spectral_end, scan->approximation,
               scan->sos_offset, scan->run_start_offset, scan->declared_length,
               scan->header_end, scan->data_offset, scan->terminator_offset,
               scan->terminator_run_start, scan->terminator_code,
               scan->data_end, scan->raw_data_length, scan->stuffing_count,
               scan->fill_ff_count, scan->restart_total);
        for (j = 0; j < scan->component_count; ++j) {
            const jpegscan_scan_component *component = &scan->components[j];
            if (j != 0) {
                printf(",");
            }
            printf("{\"component_id\":%u,\"dc_table_id\":%u,"
                   "\"ac_table_id\":%u}",
                   component->component_id, component->dc_table_id,
                   component->ac_table_id);
        }
        printf("],\"restarts\":[");
        for (j = 0; j < scan->restart_count; ++j) {
            const jpegscan_restart *restart = &scan->restarts[j];
            if (j != 0) {
                printf(",");
            }
            printf("{\"sequence\":%u,\"code\":\"FF%02X\","
                   "\"run_start_offset\":%" PRIu64 ",\"offset\":%" PRIu64 "}",
                   restart->sequence, restart->code,
                   restart->run_start_offset, restart->offset);
        }
        printf("],\"stuffing_offsets\":[");
        for (j = 0; j < scan->escape_count; ++j) {
            if (j != 0) {
                printf(",");
            }
            printf("%" PRIu64, scan->escapes[j].offset);
        }
        printf("]}");
    }
    if (report->scan_count != 0) {
        printf("\n  ");
    }
    printf("]\n}\n");
}

static void print_human_report(const jpegscan_report *report) {
    size_t i;
    if (!report->ok) {
        fprintf(stderr,
                "jpegscan: %s (%s) at offset %" PRIu64
                " (end boundary %" PRIu64 ")\n",
                report->reason, jpegscan_status_name(report->status),
                report->error_offset, report->error_end_offset);
        return;
    }
    printf("jpegscan: ok; %zu segment(s), %zu quant table(s), "
           "%zu frame(s), %zu scan(s)\n",
           report->segment_count, report->quant_table_count,
           report->frame_count, report->scan_count);
    for (i = 0; i < report->frame_count; ++i) {
        const jpegscan_frame *frame = &report->frames[i];
        printf("  frame FF%02X: %ux%u, %u component(s), offset %" PRIu64
               ", header end %" PRIu64 "\n",
               frame->marker_code, frame->width, frame->height,
               frame->component_count, frame->offset, frame->header_end);
    }
    for (i = 0; i < report->scan_count; ++i) {
        const jpegscan_scan *scan = &report->scans[i];
        printf("  scan %u: SOS@%" PRIu64 " data[%" PRIu64 ",%" PRIu64
               ") length %" PRIu64 ", terminator FF%02X@%" PRIu64
               ", restarts %" PRIu64 ", escapes %" PRIu64 "\n",
               scan->ordinal, scan->sos_offset, scan->data_offset,
               scan->data_end, scan->raw_data_length,
               scan->terminator_code, scan->terminator_offset,
               scan->restart_total, scan->stuffing_count);
    }
}

static int run_scan(int argc, char **argv) {
    const char *path = NULL;
    int as_json = 0;
    int strict_semantics = 1;
    int counts_only = 0;
    size_t chunk_size = 65536;
    int index;
    FILE *input;
    unsigned char *buffer;
    size_t bytes_read;
    jpegscan_options options;
    jpegscan_scanner *scanner;
    const jpegscan_report *report;
    jpegscan_status status = JPEGSCAN_OK;
    int exit_code = 0;

    for (index = 1; index < argc; ++index) {
        const char *argument = argv[index];
        if (strcmp(argument, "--json") == 0) {
            as_json = 1;
        } else if (strcmp(argument, "--lenient") == 0) {
            strict_semantics = 0;
        } else if (strcmp(argument, "--counts-only") == 0) {
            counts_only = 1;
        } else if (strcmp(argument, "--chunk-size") == 0) {
            char *end = NULL;
            unsigned long long value;
            if (index + 1 >= argc) {
                fprintf(stderr, "missing value for --chunk-size\n");
                return 2;
            }
            value = strtoull(argv[++index], &end, 10);
            if (end == argv[index] || *end != '\0' || value == 0 ||
                value > 64u * 1024u * 1024u) {
                fprintf(stderr, "invalid --chunk-size\n");
                return 2;
            }
            chunk_size = (size_t)value;
        } else if (strcmp(argument, "-h") == 0 ||
                   strcmp(argument, "--help") == 0) {
            print_usage(stdout, argv[0]);
            return 0;
        } else if (argument[0] == '-') {
            fprintf(stderr, "unknown option: %s\n", argument);
            print_usage(stderr, argv[0]);
            return 2;
        } else if (path == NULL) {
            path = argument;
        } else {
            fprintf(stderr, "unexpected argument: %s\n", argument);
            return 2;
        }
    }
    if (path == NULL) {
        print_usage(stderr, argv[0]);
        return 2;
    }

    if (strcmp(path, "-") == 0) {
        input = stdin;
    } else {
        input = fopen(path, "rb");
        if (input == NULL) {
            fprintf(stderr, "cannot open %s: ", path);
            perror("fopen");
            return 4;
        }
    }

    buffer = malloc(chunk_size);
    if (buffer == NULL) {
        fprintf(stderr, "out of memory\n");
        if (input != stdin) {
            fclose(input);
        }
        return 1;
    }

    options = *jpegscan_options_default();
    options.strict_semantics = strict_semantics;
    if (counts_only) {
        options.collect_restart_offsets = 0;
        options.collect_escape_offsets = 0;
    }
    scanner = jpegscan_scanner_create(&options);
    if (scanner == NULL) {
        fprintf(stderr, "cannot create scanner\n");
        free(buffer);
        if (input != stdin) {
            fclose(input);
        }
        return 1;
    }

    while ((bytes_read = fread(buffer, 1, chunk_size, input)) > 0) {
        status = jpegscan_scanner_feed(scanner, buffer, bytes_read);
        if (status != JPEGSCAN_OK) {
            break;
        }
    }
    if (ferror(input)) {
        fprintf(stderr, "read error on %s\n", path);
        exit_code = 4;
    } else if (status == JPEGSCAN_OK) {
        status = jpegscan_scanner_finish(scanner);
    } else {
        (void)jpegscan_scanner_finish(scanner);
    }

    report = jpegscan_scanner_report(scanner);
    if (as_json) {
        print_json_report(report);
    } else {
        print_human_report(report);
    }
    if (exit_code == 0 && status != JPEGSCAN_OK) {
        exit_code = 3;
    }

    jpegscan_scanner_destroy(scanner);
    free(buffer);
    if (input != stdin) {
        fclose(input);
    }
    return exit_code;
}

int main(int argc, char **argv) {
    if (argc >= 2 &&
        (strcmp(argv[1], "--version") == 0 ||
         strcmp(argv[1], "-V") == 0)) {
        printf("jpegscan %s\n", jpegscan_version());
        return 0;
    }
    if (argc < 2 || strcmp(argv[1], "scan") == 0) {
        if (argc >= 2 && strcmp(argv[1], "scan") == 0) {
            return run_scan(argc - 1, argv + 1);
        }
        print_usage(stderr, argv[0]);
        return 2;
    }
    if (strcmp(argv[1], "scan") == 0) {
        return run_scan(argc - 1, argv + 1);
    }
    fprintf(stderr, "unknown command: %s\n", argv[1]);
    print_usage(stderr, argv[0]);
    return 2;
}
