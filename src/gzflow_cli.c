#define _POSIX_C_SOURCE 200809L

#include "gzflow.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct {
    FILE *file;
    size_t chunk_size;
    uint64_t rng_seed;
    uint64_t rng_state;
    int random_chunks;
} CliFileSource;

static uint64_t cli_lcg_next(uint64_t *state) {
    *state = *state * 6364136223846793005ULL + 1442695040888963407ULL;
    return *state;
}

static gzflow_status cli_file_read(void *context, uint8_t *destination,
                                 size_t capacity, size_t *read_count) {
    CliFileSource *source = (CliFileSource *)context;
    size_t wanted = capacity;
    if (source->random_chunks) {
        size_t cut = 1U + (size_t)(cli_lcg_next(&source->rng_state) % 64U);
        if (cut < wanted)
            wanted = cut;
    } else if (source->chunk_size != 0 && source->chunk_size < wanted) {
        wanted = source->chunk_size;
    }

    size_t count = fread(destination, 1, wanted, source->file);
    *read_count = count;
    if (count < wanted && ferror(source->file))
        return GZFLOW_ERR_IO;
    return GZFLOW_OK;
}

static gzflow_status cli_file_rewind(void *context, uint64_t offset) {
    CliFileSource *source = (CliFileSource *)context;
    if (fseek(source->file, (long)offset, SEEK_SET) != 0)
        return GZFLOW_ERR_IO;
    source->rng_state = source->rng_seed;
    clearerr(source->file);
    return GZFLOW_OK;
}

static gzflow_status cli_file_write(void *context, const uint8_t *data,
                                  size_t size) {
    FILE *file = (FILE *)context;
    if (fwrite(data, 1, size, file) != size)
        return GZFLOW_ERR_SINK;
    return GZFLOW_OK;
}

static uint8_t *read_file_all(const char *path, size_t *size_out) {
    FILE *file = fopen(path, "rb");
    if (file == NULL)
        return NULL;
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return NULL;
    }
    long length = ftell(file);
    if (length < 0 || fseek(file, 0, SEEK_SET) != 0) {
        fclose(file);
        return NULL;
    }
    uint8_t *data = malloc((size_t)length + 1);
    if (data == NULL) {
        fclose(file);
        return NULL;
    }
    size_t read_count = fread(data, 1, (size_t)length, file);
    fclose(file);
    if (read_count != (size_t)length) {
        free(data);
        return NULL;
    }
    *size_out = read_count;
    return data;
}

static void write_json_escaped(FILE *out, const char *text) {
    fputc('"', out);
    for (const unsigned char *p = (const unsigned char *)text; *p != '\0';
         ++p) {
        switch (*p) {
        case '"': fputs("\\\"", out); break;
        case '\\': fputs("\\\\", out); break;
        case '\n': fputs("\\n", out); break;
        case '\r': fputs("\\r", out); break;
        case '\t': fputs("\\t", out); break;
        default:
            if (*p < 0x20)
                fprintf(out, "\\u%04x", *p);
            else
                fputc(*p, out);
            break;
        }
    }
    fputc('"', out);
}

static void write_report_json(FILE *out, const gzflow_report *report) {
    fputs("{\n", out);
    fprintf(out, "  \"status\": \"%s\",\n",
            gzflow_status_name(report->status));
    fputs("  \"ok\": ", out);
    fputs(report->status == GZFLOW_OK ? "true,\n" : "false,\n", out);
    fputs("  \"message\": ", out);
    write_json_escaped(out, report->message);
    fprintf(out, ",\n  \"input_bytes\": %llu,\n",
            (unsigned long long)report->input_bytes);
    fprintf(out, "  \"output_bytes\": %llu,\n",
            (unsigned long long)report->output_bytes);
    fprintf(out, "  \"member_count\": %llu,\n",
            (unsigned long long)report->member_count);
    fprintf(out, "  \"error_offset\": %llu,\n",
            (unsigned long long)report->error_offset);
    fprintf(out, "  \"error_member_index\": %u,\n",
            report->error_member_index);
    fprintf(out, "  \"expected_checksum\": %u,\n",
            report->expected_checksum);
    fprintf(out, "  \"actual_checksum\": %u,\n",
            report->actual_checksum);
    fprintf(out, "  \"peak_decoder_bytes\": %zu,\n",
            report->peak_decoder_bytes);
    fprintf(out, "  \"peak_window_bytes\": %zu,\n",
            report->peak_window_bytes);
    fputs("  \"members\": [", out);
    for (size_t i = 0; i < report->member_count; ++i) {
        const gzflow_member_info *member = &report->members[i];
        fprintf(out, "%s\n    {", i == 0 ? "" : ",");
        fprintf(out, "\"index\": %llu, ",
                (unsigned long long)member->index);
        fprintf(out, "\"format\": \"%s\", ",
                member->format == 1 ? "gzip" : "zlib");
        fprintf(out, "\"header_offset\": %llu, ",
                (unsigned long long)member->header_offset);
        fprintf(out, "\"payload_offset\": %llu, ",
                (unsigned long long)member->payload_offset);
        fprintf(out, "\"trailer_offset\": %llu, ",
                (unsigned long long)member->trailer_offset);
        fprintf(out, "\"member_end_offset\": %llu, ",
                (unsigned long long)member->member_end_offset);
        fprintf(out, "\"deflate_bytes\": %llu, ",
                (unsigned long long)member->deflate_bytes);
        fprintf(out, "\"output_bytes\": %llu, ",
                (unsigned long long)member->output_bytes);
        fprintf(out, "\"expected_checksum\": %u, ",
                member->expected_checksum);
        fprintf(out, "\"actual_checksum\": %u, ",
                member->actual_checksum);
        fprintf(out, "\"dictionary_id\": %u, ",
                member->dictionary_id);
        fprintf(out, "\"has_dictionary\": %s",
                member->has_dictionary ? "true" : "false");
        fputs("}", out);
    }
    if (report->member_count != 0)
        fputc('\n', out);
    fputs("  ]\n}\n", out);
}

static void usage(const char *program) {
    fprintf(stderr,
            "Usage:\n"
            "  %s decode [options] INPUT OUTPUT\n"
            "  %s test   [options] INPUT\n"
            "  %s info   [--json PATH] INPUT\n"
            "\n"
            "Options:\n"
            "  --chunk BYTES        Source read granularity (default 4096)\n"
            "  --random-seed SEED   Use deterministic random 1..64 byte cuts\n"
            "  --dictionary PATH     Preset zlib dictionary\n"
            "  --mode MODE          strict (default) or stream\n"
            "  --report PATH        Write structured JSON report\n"
            "  -h, --help           Show this help\n",
            program, program, program);
}

typedef struct CliConfig {
    const char *command;
    const char *input;
    const char *output;
    const char *dictionary_path;
    const char *report_path;
    size_t chunk_size;
    uint64_t random_seed;
    int random_chunks;
    int strict;
} CliConfig;

static int parse_args(int argc, char **argv, CliConfig *config) {
    memset(config, 0, sizeof(*config));
    config->chunk_size = 4096;
    config->strict = 1;
    if (argc < 2)
        return 0;
    config->command = argv[1];
    if (strcmp(config->command, "-h") == 0 ||
        strcmp(config->command, "--help") == 0) {
        usage(argv[0]);
        exit(0);
    }
    if (strcmp(config->command, "decode") != 0 &&
        strcmp(config->command, "test") != 0 &&
        strcmp(config->command, "info") != 0)
        return 0;

    int positional = 0;
    for (int i = 2; i < argc; ++i) {
        const char *arg = argv[i];
        if (strcmp(arg, "--chunk") == 0 && i + 1 < argc) {
            config->chunk_size = (size_t)strtoull(argv[++i], NULL, 10);
        } else if (strcmp(arg, "--random-seed") == 0 && i + 1 < argc) {
            config->random_seed = strtoull(argv[++i], NULL, 10);
            config->random_chunks = 1;
        } else if (strcmp(arg, "--dictionary") == 0 && i + 1 < argc) {
            config->dictionary_path = argv[++i];
        } else if (strcmp(arg, "--report") == 0 && i + 1 < argc) {
            config->report_path = argv[++i];
        } else if (strcmp(arg, "--json") == 0 && i + 1 < argc) {
            config->report_path = argv[++i];
        } else if (strcmp(arg, "--mode") == 0 && i + 1 < argc) {
            const char *mode = argv[++i];
            config->strict = strcmp(mode, "strict") == 0;
            if (strcmp(mode, "strict") != 0 && strcmp(mode, "stream") != 0)
                return 0;
        } else if (strcmp(arg, "-h") == 0 || strcmp(arg, "--help") == 0) {
            usage(argv[0]);
            exit(0);
        } else if (arg[0] == '-') {
            return 0;
        } else if (positional == 0) {
            config->input = arg;
            positional = 1;
        } else if (positional == 1 &&
                   strcmp(config->command, "decode") == 0) {
            config->output = arg;
            positional = 2;
        } else {
            return 0;
        }
    }

    if (config->input == NULL)
        return 0;
    if (strcmp(config->command, "decode") == 0 && config->output == NULL)
        return 0;
    return 1;
}

int main(int argc, char **argv) {
    CliConfig config;
    if (!parse_args(argc, argv, &config)) {
        usage(argv[0]);
        return 2;
    }

    FILE *input_file = NULL;
    int input_is_stdin = strcmp(config.input, "-") == 0;
    if (input_is_stdin) {
        input_file = stdin;
    } else {
        input_file = fopen(config.input, "rb");
        if (input_file == NULL) {
            fprintf(stderr, "cannot open input '%s': %s\n", config.input,
                    strerror(errno));
            return 4;
        }
    }

    CliFileSource source_context = {
        .file = input_file,
        .chunk_size = config.chunk_size,
        .rng_seed = config.random_seed,
        .rng_state = config.random_seed,
        .random_chunks = config.random_chunks,
    };
    gzflow_source source;
    memset(&source, 0, sizeof(source));
    source.ctx = &source_context;
    source.read = cli_file_read;
    source.rewind = cli_file_rewind;
    if (input_is_stdin)
        source.rewind = NULL;

    uint8_t *dictionary = NULL;
    size_t dictionary_size = 0;
    if (config.dictionary_path != NULL) {
        dictionary = read_file_all(config.dictionary_path, &dictionary_size);
        if (dictionary == NULL) {
            fprintf(stderr, "cannot read dictionary '%s'\n",
                    config.dictionary_path);
            if (!input_is_stdin)
                fclose(input_file);
            return 4;
        }
    }

    FILE *output_file = NULL;
    char *temporary_path = NULL;
    gzflow_sink sink;
    memset(&sink, 0, sizeof(sink));

    if (strcmp(config.command, "decode") == 0) {
        if (strcmp(config.output, "-") == 0) {
            output_file = stdout;
        } else {
            size_t path_length = strlen(config.output) + 32;
            temporary_path = malloc(path_length);
            if (temporary_path == NULL) {
                fprintf(stderr, "out of memory\n");
                return 13;
            }
            snprintf(temporary_path, path_length, "%s.tmp.XXXXXX",
                     config.output);
            int fd = mkstemp(temporary_path);
            if (fd < 0) {
                fprintf(stderr, "cannot create temporary output for '%s'\n",
                        config.output);
                free(temporary_path);
                free(dictionary);
                if (!input_is_stdin)
                    fclose(input_file);
                return 4;
            }
            output_file = fdopen(fd, "wb");
            if (output_file == NULL) {
                close(fd);
                unlink(temporary_path);
                free(temporary_path);
                free(dictionary);
                if (!input_is_stdin)
                    fclose(input_file);
                return 4;
            }
        }
        sink.ctx = output_file;
        sink.write = cli_file_write;
    }

    gzflow_options options;
    memset(&options, 0, sizeof(options));
    options.strict_verified_publish = config.strict;
    options.dictionary = dictionary;
    options.dictionary_size = dictionary_size;

    gzflow_report report;
    gzflow_report_init(&report);
    gzflow_status status =
        gzflow_decode(&source, sink.write != NULL ? &sink : NULL, &options,
                      &report);

    if (config.report_path != NULL) {
        FILE *report_file = fopen(config.report_path, "w");
        if (report_file != NULL) {
            write_report_json(report_file, &report);
            fclose(report_file);
        }
    }

    int exit_code = 0;
    if (status != GZFLOW_OK) {
        fprintf(stderr, "gzflow: %s at offset %llu (member %u): %s\n",
                gzflow_status_name(status),
                (unsigned long long)report.error_offset,
                report.error_member_index, report.message);
        exit_code = status == GZFLOW_ERR_TRUNCATED ? 3 :
                   status == GZFLOW_ERR_CHECKSUM ? 9 : 1;
        if (output_file != NULL && output_file != stdout) {
            fclose(output_file);
            unlink(temporary_path);
        }
    } else if (strcmp(config.command, "decode") == 0 &&
               output_file != stdout) {
        if (fclose(output_file) != 0) {
            fprintf(stderr, "cannot close output '%s'\n", config.output);
            unlink(temporary_path);
            exit_code = 4;
        } else if (rename(temporary_path, config.output) != 0) {
            fprintf(stderr, "cannot publish output '%s': %s\n",
                    config.output, strerror(errno));
            unlink(temporary_path);
            exit_code = 4;
        } else {
            fprintf(stderr,
                    "gzflow: %llu members, %llu output bytes -> %s\n",
                    (unsigned long long)report.member_count,
                    (unsigned long long)report.output_bytes, config.output);
        }
    } else if (strcmp(config.command, "info") == 0 &&
               config.report_path == NULL) {
        write_report_json(stdout, &report);
    } else if (status == GZFLOW_OK) {
        fprintf(stderr,
                "gzflow: ok: %llu members, %llu compressed input bytes, "
                "%llu output bytes\n",
                (unsigned long long)report.member_count,
                (unsigned long long)report.input_bytes,
                (unsigned long long)report.output_bytes);
    }

    free(temporary_path);
    free(dictionary);
    gzflow_report_free(&report);
    if (!input_is_stdin)
        fclose(input_file);
    return exit_code;
}
