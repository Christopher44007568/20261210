#include "lz4frame.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    FILE *file;
    size_t chunk_limit;
} FileSourceContext;

typedef struct {
    FILE *file;
} FileSinkContext;

static lz4f_status file_source_read(void *context, uint8_t *destination,
                                    size_t capacity, size_t *read_count) {
    FileSourceContext *source = (FileSourceContext *)context;
    size_t wanted = capacity;
    if (source->chunk_limit != 0 && wanted > source->chunk_limit)
        wanted = source->chunk_limit;

    size_t count = fread(destination, 1, wanted, source->file);
    *read_count = count;
    if (count == 0 && ferror(source->file))
        return LZ4F_ERR_IO;
    return LZ4F_OK;
}

static lz4f_status file_sink_write(void *context, const uint8_t *data,
                                    size_t size) {
    FileSinkContext *sink = (FileSinkContext *)context;
    size_t written = fwrite(data, 1, size, sink->file);
    return written == size ? LZ4F_OK : LZ4F_ERR_IO;
}

static lz4f_status null_sink_write(void *context, const uint8_t *data,
                                    size_t size) {
    (void)context;
    (void)data;
    (void)size;
    return LZ4F_OK;
}

static lz4f_status info_block_callback(void *context,
                                       const lz4f_block_event *event) {
    FILE *out = (FILE *)context;
    fprintf(out,
            "block frame=%llu index=%llu offset=%llu compressed=%u "
            "decoded=%u %s%s\n",
            (unsigned long long)event->frame_index,
            (unsigned long long)event->block_index,
            (unsigned long long)event->header_offset,
            event->compressed_size, event->decoded_size,
            event->uncompressed ? "uncompressed" : "lz4",
            event->block_checksum_present ? " block-checksum" : "");
    return LZ4F_OK;
}

static void print_report_json(FILE *out, const lz4f_report *report) {
    fprintf(out,
            "{\"status\":%d,\"ok\":%s,\"bytes_consumed\":%llu,"
            "\"output_bytes\":%llu,\"frames\":%llu,\"blocks\":%llu,"
            "\"skippable_frames\":%llu,\"peak_buffer_bytes\":%llu,"
            "\"max_block_size\":%u,\"independent\":%d,"
            "\"block_checksums\":%d,\"content_checksums\":%d,"
            "\"content_size_present\":%d,\"content_size\":%llu,"
            "\"error_offset\":%llu,\"error_frame\":%llu,"
            "\"error_block\":%llu,\"expected_checksum\":%u,"
            "\"actual_checksum\":%u,\"message\":\"",
            (int)report->status, report->status == LZ4F_OK ? "true" : "false",
            (unsigned long long)report->bytes_consumed,
            (unsigned long long)report->output_bytes,
            (unsigned long long)report->frames,
            (unsigned long long)report->blocks,
            (unsigned long long)report->skippable_frames,
            (unsigned long long)report->peak_buffer_bytes,
            report->max_block_size, report->independent,
            report->block_checksums, report->content_checksums,
            report->content_size_present,
            (unsigned long long)report->content_size,
            (unsigned long long)report->error_offset,
            (unsigned long long)report->error_frame,
            (unsigned long long)report->error_block,
            report->expected_checksum, report->actual_checksum);
    for (const char *p = report->message; *p != '\0'; ++p) {
        if (*p == '"' || *p == '\\')
            fputc('\\', out);
        fputc(*p, out);
    }
    fputs("\"}\n", out);
}

static void print_failure(const char *input, const lz4f_report *report) {
    fprintf(stderr, "lz4frame: %s: %s\n", input,
            lz4f_strerror(report->status));
    if (report->message[0] != '\0')
        fprintf(stderr, "lz4frame: %s\n", report->message);
    fprintf(stderr,
            "lz4frame: diagnostic offset=%llu frame=%llu block=%llu "
            "consumed=%llu output=%llu\n",
            (unsigned long long)report->error_offset,
            (unsigned long long)report->error_frame,
            (unsigned long long)report->error_block,
            (unsigned long long)report->bytes_consumed,
            (unsigned long long)report->output_bytes);
}

static FILE *open_input(const char *path) {
    if (strcmp(path, "-") == 0)
        return stdin;
    return fopen(path, "rb");
}

static FILE *open_output(const char *path) {
    if (strcmp(path, "-") == 0)
        return stdout;
    return fopen(path, "wb");
}

static uint8_t *read_entire_file(const char *path, size_t *length) {
    FILE *file = fopen(path, "rb");
    if (file == NULL)
        return NULL;
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return NULL;
    }
    long size = ftell(file);
    if (size < 0) {
        fclose(file);
        return NULL;
    }
    rewind(file);
    uint8_t *data = (uint8_t *)malloc((size_t)size ? (size_t)size : 1);
    if (data == NULL) {
        fclose(file);
        return NULL;
    }
    size_t read_count = fread(data, 1, (size_t)size, file);
    fclose(file);
    if (read_count != (size_t)size) {
        free(data);
        return NULL;
    }
    *length = (size_t)size;
    return data;
}

static int run_decode(int argc, char **argv, int first, int verify_only,
                      int force_info) {
    const char *input_path = NULL;
    const char *output_path = "-";
    size_t read_chunk = LZ4F_IO_BUFFER_SIZE;
    int json_report = 0;
    int info_blocks = force_info;
    const char *dictionary_path = NULL;

    for (int i = first; i < argc; ++i) {
        if (strcmp(argv[i], "--read-chunk") == 0) {
            if (++i >= argc) {
                fprintf(stderr, "lz4frame: --read-chunk requires a value\n");
                return 2;
            }
            read_chunk = (size_t)strtoull(argv[i], NULL, 10);
            if (read_chunk == 0) {
                fprintf(stderr, "lz4frame: --read-chunk must be positive\n");
                return 2;
            }
        } else if (strcmp(argv[i], "--json") == 0) {
            json_report = 1;
        } else if (strcmp(argv[i], "--info") == 0) {
            info_blocks = 1;
        } else if (strcmp(argv[i], "--dictionary") == 0) {
            if (++i >= argc) {
                fprintf(stderr, "lz4frame: --dictionary requires a path\n");
                return 2;
            }
            dictionary_path = argv[i];
        } else if (strcmp(argv[i], "-h") == 0 ||
                   strcmp(argv[i], "--help") == 0) {
            fprintf(stdout,
                    "Usage: lz4frame decode [options] <input.lz4> [output]\n"
                    "       lz4frame test [options] <input.lz4>\n"
                    "       lz4frame info <input.lz4>\n"
                    "\nOptions:\n"
                    "  --read-chunk N  Force source reads of at most N bytes\n"
                    "  --json          Write a JSON report to stderr\n"
                    "  --info          Print block boundaries while decoding\n"
                    "  --dictionary P  Supply an external LZ4 dictionary\n");
            return 0;
        } else if (input_path == NULL) {
            input_path = argv[i];
        } else if (!verify_only && strcmp(output_path, "-") == 0) {
            output_path = argv[i];
        } else {
            fprintf(stderr, "lz4frame: unexpected argument '%s'\n", argv[i]);
            return 2;
        }
    }

    if (input_path == NULL) {
        fprintf(stderr, "lz4frame: missing input file\n");
        return 2;
    }
    if (verify_only)
        output_path = "-";

    FILE *input = open_input(input_path);
    if (input == NULL) {
        fprintf(stderr, "lz4frame: cannot open input '%s'\n", input_path);
        return 2;
    }
    FILE *output = verify_only ? NULL : open_output(output_path);
    if (!verify_only && output == NULL) {
        fprintf(stderr, "lz4frame: cannot open output '%s'\n", output_path);
        if (input != stdin)
            fclose(input);
        return 2;
    }

    FileSourceContext source_context = {input, read_chunk};
    lz4f_source source = {&source_context, file_source_read};
    FileSinkContext sink_context = {output};
    lz4f_sink sink = {&sink_context, file_sink_write};
    lz4f_sink null_sink = {NULL, null_sink_write};
    lz4f_options options;
    memset(&options, 0, sizeof(options));
    if (info_blocks) {
        options.on_block = info_block_callback;
        options.block_ctx = stdout;
    }
    uint8_t *dictionary_data = NULL;
    size_t dictionary_size = 0;
    if (dictionary_path != NULL) {
        dictionary_data = read_entire_file(dictionary_path, &dictionary_size);
        if (dictionary_data == NULL) {
            fprintf(stderr,
                    "lz4frame: cannot read dictionary '%s'\n",
                    dictionary_path);
            if (output != NULL && output != stdout)
                fclose(output);
            if (input != stdin)
                fclose(input);
            return 2;
        }
        options.dictionary = dictionary_data;
        options.dictionary_size = dictionary_size;
    }

    lz4f_report report;
    lz4f_status status = lz4f_decode(
        &source, verify_only ? &null_sink : &sink, &options, &report);

    if (output != NULL && output != stdout)
        fclose(output);
    if (input != stdin)
        fclose(input);
    free(dictionary_data);

    if (json_report)
        print_report_json(stderr, &report);
    if (status != LZ4F_OK) {
        print_failure(input_path, &report);
        return 1;
    }

    if (!json_report && !info_blocks) {
        fprintf(stderr,
                "lz4frame: decoded %llu bytes in %llu block(s), %llu "
                "frame(s), %llu skippable frame(s)\n",
                (unsigned long long)report.output_bytes,
                (unsigned long long)report.blocks,
                (unsigned long long)report.frames,
                (unsigned long long)report.skippable_frames);
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[1], "decode") == 0)
        return run_decode(argc, argv, 2, 0, 0);
    if (argc >= 2 && strcmp(argv[1], "test") == 0)
        return run_decode(argc, argv, 2, 1, 0);
    if (argc >= 2 && strcmp(argv[1], "info") == 0) {
        return run_decode(argc, argv, 2, 1, 1);
    }
    if (argc >= 2 &&
        (strcmp(argv[1], "--version") == 0 || strcmp(argv[1], "-V") == 0)) {
        printf("lz4frame 1.0.0 (strict streaming LZ4 frame decoder)\n");
        return 0;
    }
    return run_decode(argc, argv, 1, 0, 0);
}
