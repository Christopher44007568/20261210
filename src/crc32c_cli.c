#define _POSIX_C_SOURCE 200809L
#define _FILE_OFFSET_BITS 64

#include "crc32c_stream.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CLI_EXIT_USAGE 2
#define CLI_EXIT_MISMATCH 3
#define CLI_EXIT_CHECKPOINT 4
#define CLI_EXIT_IO 7
#define CLI_EXIT_LIBRARY 8

typedef struct {
    const char *command;
    const char *checkpoint_input;
    const char *checkpoint_output;
    const char *expected_text;
    uint64_t limit_bytes;
    int has_limit;
    size_t chunk_size;
    const char *files[64];
    int file_count;
} cli_options;

typedef struct {
    crc32c_stream_t stream;
    uint8_t *buffer;
    size_t chunk_size;
} scanner;

static void print_usage(FILE *output) {
    fputs(
        "Usage:\n"
        "  crc32c hash [--chunk-size BYTES] [--checkpoint-out PATH] [FILE...]\n"
        "  crc32c checkpoint FILE --limit BYTES --output PATH [--chunk-size BYTES]\n"
        "  crc32c resume FILE --checkpoint PATH [--chunk-size BYTES]\n"
        "  crc32c verify FILE --expected HEX8 [--chunk-size BYTES]\n"
        "  crc32c version\n"
        "\n"
        "FILE may be '-' for standard input.  The hash command defaults to stdin.\n",
        output);
}

static int parse_size(const char *text, size_t *value) {
    if (text == NULL || *text == '\0') {
        return -1;
    }
    errno = 0;
    char *end = NULL;
    unsigned long long parsed = strtoull(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0') {
        return -1;
    }
    *value = (size_t)parsed;
    return 0;
}

static int parse_uint64(const char *text, uint64_t *value) {
    if (text == NULL || *text == '\0') {
        return -1;
    }
    errno = 0;
    char *end = NULL;
    unsigned long long parsed = strtoull(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0') {
        return -1;
    }
    *value = (uint64_t)parsed;
    return 0;
}

static int parse_hex32(const char *text, uint32_t *value) {
    if (text == NULL || *text == '\0') {
        return -1;
    }
    errno = 0;
    char *end = NULL;
    unsigned long parsed = strtoul(text, &end, 16);
    if (errno != 0 || end == text || *end != '\0' || parsed > UINT32_MAX) {
        return -1;
    }
    *value = (uint32_t)parsed;
    return 0;
}

static int add_file(cli_options *options, const char *path) {
    if (options->file_count >= (int)(sizeof(options->files) / sizeof(options->files[0]))) {
        fprintf(stderr, "crc32c: too many input files\n");
        return -1;
    }
    options->files[options->file_count++] = path;
    return 0;
}

static int parse_args(int argc, char **argv, cli_options *options) {
    memset(options, 0, sizeof(*options));
    options->chunk_size = CRC32C_RECOMMENDED_CHUNK_SIZE;

    if (argc < 2) {
        print_usage(stderr);
        return -1;
    }
    if (strcmp(argv[1], "-h") == 0 || strcmp(argv[1], "--help") == 0 ||
        strcmp(argv[1], "help") == 0) {
        print_usage(stdout);
        return 1;
    }
    if (strcmp(argv[1], "version") == 0) {
        printf("crc32c-stream %s\n", CRC32C_LIBRARY_VERSION);
        printf("CRC-32C Castagnoli; SSE4.2 runtime=%s\n",
               crc32c_hardware_supported() ? "available" : "unavailable");
        return 1;
    }

    int index = 1;
    if (strcmp(argv[1], "hash") == 0 || strcmp(argv[1], "checkpoint") == 0 ||
        strcmp(argv[1], "resume") == 0 || strcmp(argv[1], "verify") == 0) {
        options->command = argv[1];
        index = 2;
    } else if (argv[1][0] != '-') {
        options->command = "hash";
        if (add_file(options, argv[1]) != 0) {
            return -1;
        }
        index = 2;
    } else {
        fprintf(stderr, "crc32c: unknown command '%s'\n", argv[1]);
        print_usage(stderr);
        return -1;
    }

    for (; index < argc; ++index) {
        const char *argument = argv[index];
        if (strcmp(argument, "--") == 0) {
            for (++index; index < argc; ++index) {
                if (add_file(options, argv[index]) != 0) {
                    return -1;
                }
            }
            break;
        }
        if (strcmp(argument, "--chunk-size") == 0) {
            if (++index >= argc || parse_size(argv[index], &options->chunk_size) != 0 ||
                options->chunk_size == 0) {
                fprintf(stderr, "crc32c: --chunk-size requires a positive integer\n");
                return -1;
            }
        } else if (strcmp(argument, "--checkpoint") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "crc32c: --checkpoint requires a path\n");
                return -1;
            }
            options->checkpoint_input = argv[index];
        } else if (strcmp(argument, "--checkpoint-out") == 0 ||
                   strcmp(argument, "--output") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "crc32c: %s requires a path\n", argument);
                return -1;
            }
            options->checkpoint_output = argv[index];
        } else if (strcmp(argument, "--expected") == 0) {
            if (++index >= argc) {
                fprintf(stderr, "crc32c: --expected requires a hex32 value\n");
                return -1;
            }
            options->expected_text = argv[index];
        } else if (strcmp(argument, "--limit") == 0) {
            if (++index >= argc || parse_uint64(argv[index], &options->limit_bytes) != 0) {
                fprintf(stderr, "crc32c: --limit requires a nonnegative integer\n");
                return -1;
            }
            options->has_limit = 1;
        } else if (argument[0] == '-' && strcmp(argument, "-") != 0) {
            fprintf(stderr, "crc32c: unknown option '%s'\n", argument);
            return -1;
        } else if (add_file(options, argument) != 0) {
            return -1;
        }
    }

    return 0;
}

static FILE *open_input(const char *path) {
    if (strcmp(path, "-") == 0) {
        return stdin;
    }
    return fopen(path, "rb");
}

static int scanner_allocate(scanner *scan, size_t chunk_size) {
    memset(scan, 0, sizeof(*scan));
    if (chunk_size == 0) {
        chunk_size = CRC32C_RECOMMENDED_CHUNK_SIZE;
    }
    scan->buffer = malloc(chunk_size);
    if (scan->buffer == NULL) {
        fprintf(stderr, "crc32c: out of memory for %zu-byte chunk buffer\n", chunk_size);
        return -1;
    }
    scan->chunk_size = chunk_size;
    if (crc32c_stream_init(&scan->stream) != CRC32C_OK) {
        free(scan->buffer);
        return -1;
    }
    return 0;
}

static void scanner_free(scanner *scan) {
    free(scan->buffer);
    scan->buffer = NULL;
}

static int scan_stream(FILE *input, scanner *scan, uint64_t max_bytes) {
    uint64_t done = 0;
    while (done < max_bytes) {
        uint64_t remaining = max_bytes - done;
        size_t wanted = scan->chunk_size;
        if (remaining < wanted) {
            wanted = (size_t)remaining;
        }

        size_t received = fread(scan->buffer, 1, wanted, input);
        if (received > 0) {
            crc32c_status_t status =
                crc32c_stream_update(&scan->stream, scan->buffer, received);
            if (status != CRC32C_OK) {
                fprintf(stderr, "crc32c: update failed: %s\n",
                        crc32c_status_string(status));
                return -1;
            }
            done += (uint64_t)received;
        }

        if (received < wanted) {
            if (ferror(input)) {
                fprintf(stderr, "crc32c: read error: %s\n", strerror(errno));
                return -1;
            }
            break;
        }
    }
    return 0;
}

static int read_checkpoint_file(const char *path, uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE]) {
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        fprintf(stderr, "crc32c: cannot open checkpoint '%s': %s\n",
                path, strerror(errno));
        return -1;
    }

    size_t received = fread(checkpoint, 1, CRC32C_CHECKPOINT_SIZE, file);
    if (received != CRC32C_CHECKPOINT_SIZE) {
        fprintf(stderr, "crc32c: checkpoint '%s' is truncated\n", path);
        fclose(file);
        return -1;
    }
    int extra = fgetc(file);
    if (extra != EOF) {
        fprintf(stderr, "crc32c: checkpoint '%s' has trailing bytes\n", path);
        fclose(file);
        return -1;
    }
    if (ferror(file)) {
        fprintf(stderr, "crc32c: cannot read checkpoint '%s': %s\n",
                path, strerror(errno));
        fclose(file);
        return -1;
    }
    if (fclose(file) != 0) {
        fprintf(stderr, "crc32c: cannot close checkpoint '%s': %s\n",
                path, strerror(errno));
        return -1;
    }
    return 0;
}

static int write_checkpoint_file(const char *path,
                                const uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE]) {
    FILE *file = fopen(path, "wb");
    if (file == NULL) {
        fprintf(stderr, "crc32c: cannot create checkpoint '%s': %s\n",
                path, strerror(errno));
        return -1;
    }
    if (fwrite(checkpoint, 1, CRC32C_CHECKPOINT_SIZE, file) !=
        CRC32C_CHECKPOINT_SIZE) {
        fprintf(stderr, "crc32c: cannot write checkpoint '%s': %s\n",
                path, strerror(errno));
        fclose(file);
        return -1;
    }
    if (fclose(file) != 0) {
        fprintf(stderr, "crc32c: cannot close checkpoint '%s': %s\n",
                path, strerror(errno));
        return -1;
    }
    return 0;
}

static void print_checksum(crc32c_checksum_t checksum, const char *path) {
    if (path != NULL && strcmp(path, "-") != 0) {
        printf("%08" PRIx32 "  %s\n", checksum, path);
    } else {
        printf("%08" PRIx32 "\n", checksum);
    }
}

static int run_hash_one(const cli_options *options, const char *path);

static int run_hash(const cli_options *options) {
    if (options->file_count == 0) {
        const char *stdin_path = "-";
        return run_hash_one(options, stdin_path);
    }
    if (options->checkpoint_output != NULL && options->file_count != 1) {
        fprintf(stderr, "crc32c: --checkpoint-out requires exactly one input file\n");
        return CLI_EXIT_USAGE;
    }

    for (int index = 0; index < options->file_count; ++index) {
        int result = run_hash_one(options, options->files[index]);
        if (result != 0) {
            return result;
        }
    }
    return 0;
}

static int run_hash_one(const cli_options *options, const char *path) {
    FILE *input = open_input(path);
    if (input == NULL) {
        fprintf(stderr, "crc32c: cannot open '%s': %s\n", path, strerror(errno));
        return CLI_EXIT_IO;
    }

    scanner scan;
    if (scanner_allocate(&scan, options->chunk_size) != 0) {
        if (input != stdin) {
            fclose(input);
        }
        return CLI_EXIT_IO;
    }

    if (scan_stream(input, &scan, UINT64_MAX) != 0) {
        scanner_free(&scan);
        if (input != stdin) {
            fclose(input);
        }
        return CLI_EXIT_IO;
    }

    crc32c_checksum_t checksum = 0;
    crc32c_status_t status = crc32c_stream_final(&scan.stream, &checksum);
    if (status != CRC32C_OK) {
        fprintf(stderr, "crc32c: finalize failed: %s\n", crc32c_status_string(status));
        scanner_free(&scan);
        if (input != stdin) {
            fclose(input);
        }
        return CLI_EXIT_LIBRARY;
    }

    if (options->checkpoint_output != NULL) {
        uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
        status = crc32c_stream_checkpoint(&scan.stream, checkpoint, sizeof(checkpoint));
        if (status != CRC32C_OK) {
            fprintf(stderr, "crc32c: checkpoint failed: %s\n",
                    crc32c_status_string(status));
            scanner_free(&scan);
            if (input != stdin) {
                fclose(input);
            }
            return CLI_EXIT_LIBRARY;
        }
        if (write_checkpoint_file(options->checkpoint_output, checkpoint) != 0) {
            scanner_free(&scan);
            if (input != stdin) {
                fclose(input);
            }
            return CLI_EXIT_IO;
        }
    }

    print_checksum(checksum, path);
    scanner_free(&scan);
    if (input != stdin) {
        if (fclose(input) != 0) {
            fprintf(stderr, "crc32c: cannot close '%s': %s\n", path, strerror(errno));
            return CLI_EXIT_IO;
        }
    }
    return 0;
}

static int run_checkpoint(const cli_options *options) {
    if (options->file_count != 1 || !options->has_limit ||
        options->checkpoint_output == NULL) {
        fprintf(stderr,
                "crc32c: checkpoint requires one FILE, --limit BYTES and --output PATH\n");
        print_usage(stderr);
        return CLI_EXIT_USAGE;
    }

    const char *path = options->files[0];
    FILE *input = open_input(path);
    if (input == NULL) {
        fprintf(stderr, "crc32c: cannot open '%s': %s\n", path, strerror(errno));
        return CLI_EXIT_IO;
    }

    scanner scan;
    if (scanner_allocate(&scan, options->chunk_size) != 0) {
        fclose(input);
        return CLI_EXIT_IO;
    }
    if (scan_stream(input, &scan, options->limit_bytes) != 0) {
        scanner_free(&scan);
        fclose(input);
        return CLI_EXIT_IO;
    }

    crc32c_checksum_t prefix_checksum = 0;
    crc32c_status_t status = crc32c_stream_final(&scan.stream, &prefix_checksum);
    if (status != CRC32C_OK) {
        fprintf(stderr, "crc32c: finalize failed: %s\n", crc32c_status_string(status));
        scanner_free(&scan);
        fclose(input);
        return CLI_EXIT_LIBRARY;
    }

    uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
    status = crc32c_stream_checkpoint(&scan.stream, checkpoint, sizeof(checkpoint));
    if (status != CRC32C_OK ||
        write_checkpoint_file(options->checkpoint_output, checkpoint) != 0) {
        if (status != CRC32C_OK) {
            fprintf(stderr, "crc32c: checkpoint failed: %s\n",
                    crc32c_status_string(status));
        }
        scanner_free(&scan);
        fclose(input);
        return status == CRC32C_OK ? CLI_EXIT_IO : CLI_EXIT_LIBRARY;
    }

    printf("wrote %s offset=%" PRIu64 " prefix_crc32c=%08" PRIx32 "\n",
           options->checkpoint_output, scan.stream.total_bytes, prefix_checksum);
    scanner_free(&scan);
    if (fclose(input) != 0) {
        fprintf(stderr, "crc32c: cannot close '%s': %s\n", path, strerror(errno));
        return CLI_EXIT_IO;
    }
    return 0;
}

static int run_resume(const cli_options *options) {
    if (options->file_count != 1 || options->checkpoint_input == NULL) {
        fprintf(stderr, "crc32c: resume requires one FILE and --checkpoint PATH\n");
        print_usage(stderr);
        return CLI_EXIT_USAGE;
    }

    uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
    if (read_checkpoint_file(options->checkpoint_input, checkpoint) != 0) {
        return CLI_EXIT_CHECKPOINT;
    }

    crc32c_stream_t restored;
    crc32c_status_t status =
        crc32c_stream_restore(&restored, checkpoint, sizeof(checkpoint));
    if (status != CRC32C_OK) {
        fprintf(stderr, "crc32c: invalid checkpoint '%s': %s\n",
                options->checkpoint_input, crc32c_status_string(status));
        return CLI_EXIT_CHECKPOINT;
    }

    const char *path = options->files[0];
    FILE *input = open_input(path);
    if (input == NULL) {
        fprintf(stderr, "crc32c: cannot open '%s': %s\n", path, strerror(errno));
        return CLI_EXIT_IO;
    }
    if (fseeko(input, (off_t)restored.total_bytes, SEEK_SET) != 0) {
        fprintf(stderr, "crc32c: cannot seek '%s' to offset %" PRIu64 ": %s\n",
                path, restored.total_bytes, strerror(errno));
        fclose(input);
        return CLI_EXIT_IO;
    }

    scanner scan;
    if (scanner_allocate(&scan, options->chunk_size) != 0) {
        fclose(input);
        return CLI_EXIT_IO;
    }
    scan.stream = restored;

    if (scan_stream(input, &scan, UINT64_MAX) != 0) {
        scanner_free(&scan);
        fclose(input);
        return CLI_EXIT_IO;
    }

    crc32c_checksum_t checksum = 0;
    status = crc32c_stream_final(&scan.stream, &checksum);
    if (status != CRC32C_OK) {
        fprintf(stderr, "crc32c: finalize failed: %s\n", crc32c_status_string(status));
        scanner_free(&scan);
        fclose(input);
        return CLI_EXIT_LIBRARY;
    }

    printf("%08" PRIx32 "\n", checksum);
    scanner_free(&scan);
    if (fclose(input) != 0) {
        fprintf(stderr, "crc32c: cannot close '%s': %s\n", path, strerror(errno));
        return CLI_EXIT_IO;
    }
    return 0;
}

static int run_verify(const cli_options *options) {
    if (options->file_count != 1 || options->expected_text == NULL) {
        fprintf(stderr, "crc32c: verify requires one FILE and --expected HEX8\n");
        print_usage(stderr);
        return CLI_EXIT_USAGE;
    }

    uint32_t expected = 0;
    if (parse_hex32(options->expected_text, &expected) != 0) {
        fprintf(stderr, "crc32c: invalid expected hex32 value '%s'\n",
                options->expected_text);
        return CLI_EXIT_USAGE;
    }

    const char *path = options->files[0];
    FILE *input = open_input(path);
    if (input == NULL) {
        fprintf(stderr, "crc32c: cannot open '%s': %s\n", path, strerror(errno));
        return CLI_EXIT_IO;
    }

    scanner scan;
    if (scanner_allocate(&scan, options->chunk_size) != 0) {
        fclose(input);
        return CLI_EXIT_IO;
    }
    if (scan_stream(input, &scan, UINT64_MAX) != 0) {
        scanner_free(&scan);
        fclose(input);
        return CLI_EXIT_IO;
    }

    crc32c_checksum_t actual = 0;
    crc32c_status_t status = crc32c_stream_final(&scan.stream, &actual);
    scanner_free(&scan);
    if (input != stdin) {
        fclose(input);
    }
    if (status != CRC32C_OK) {
        fprintf(stderr, "crc32c: finalize failed: %s\n", crc32c_status_string(status));
        return CLI_EXIT_LIBRARY;
    }

    if (actual == expected) {
        printf("OK %08" PRIx32 "\n", actual);
        return 0;
    }
    printf("MISMATCH expected=%08" PRIx32 " actual=%08" PRIx32 "\n", expected, actual);
    return CLI_EXIT_MISMATCH;
}

int main(int argc, char **argv) {
    cli_options options;
    int parse_result = parse_args(argc, argv, &options);
    if (parse_result > 0) {
        return 0;
    }
    if (parse_result < 0) {
        return CLI_EXIT_USAGE;
    }

    if (strcmp(options.command, "hash") == 0) {
        return run_hash(&options);
    }
    if (strcmp(options.command, "checkpoint") == 0) {
        return run_checkpoint(&options);
    }
    if (strcmp(options.command, "resume") == 0) {
        return run_resume(&options);
    }
    if (strcmp(options.command, "verify") == 0) {
        return run_verify(&options);
    }

    fprintf(stderr, "crc32c: unsupported command '%s'\n", options.command);
    return CLI_EXIT_USAGE;
}
