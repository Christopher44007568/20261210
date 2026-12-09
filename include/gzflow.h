#ifndef GZFLOW_H
#define GZFLOW_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GZFLOW_WINDOW_BYTES 32768U
#define GZFLOW_HEADER_MAX_OPTION_BYTES 65535U

typedef enum {
    GZFLOW_OK = 0,
    GZFLOW_ERR_ARGUMENT = 1,
    GZFLOW_ERR_IO = 2,
    GZFLOW_ERR_TRUNCATED = 3,
    GZFLOW_ERR_MAGIC = 4,
    GZFLOW_ERR_HEADER = 5,
    GZFLOW_ERR_HEADER_CHECKSUM = 6,
    GZFLOW_ERR_DICTIONARY = 7,
    GZFLOW_ERR_DEFLATE = 8,
    GZFLOW_ERR_CHECKSUM = 9,
    GZFLOW_ERR_LENGTH = 10,
    GZFLOW_ERR_TRAILER = 11,
    GZFLOW_ERR_SINK = 12,
    GZFLOW_ERR_ALLOC = 13,
    GZFLOW_ERR_ZLIB = 14,
    GZFLOW_ERR_NOT_SEEKABLE = 15,
    GZFLOW_ERR_NO_MEMBER = 16
} gzflow_status;

const char *gzflow_status_name(gzflow_status status);

typedef struct gzflow_source {
    void *ctx;
    gzflow_status (*read)(void *ctx, uint8_t *destination, size_t capacity,
                          size_t *read_count);
    /* Optional.  Strict verified publication uses it for the verification
       pass and then replays the member for output. */
    gzflow_status (*rewind)(void *ctx, uint64_t offset);
} gzflow_source;

typedef struct gzflow_sink {
    void *ctx;
    gzflow_status (*write)(void *ctx, const uint8_t *data, size_t size);
} gzflow_sink;

typedef struct gzflow_member_info {
    uint64_t index;
    uint64_t header_offset;
    uint64_t payload_offset;
    uint64_t trailer_offset;
    uint64_t member_end_offset;
    uint64_t deflate_bytes;
    uint64_t output_bytes;
    uint32_t expected_checksum;
    uint32_t actual_checksum;
    uint32_t dictionary_id;
    uint8_t format;       /* 1 = gzip, 2 = zlib */
    uint8_t flags;
    uint8_t has_dictionary;
    uint8_t reserved;
} gzflow_member_info;

typedef struct gzflow_report {
    gzflow_status status;
    char message[256];

    uint64_t input_bytes;
    uint64_t output_bytes;
    uint64_t member_count;
    gzflow_member_info *members;
    size_t member_capacity;

    uint64_t error_offset;
    uint32_t error_member_index;
    uint32_t expected_checksum;
    uint32_t actual_checksum;

    /* Peak live bytes allocated through the decoder accounting wrappers.
       The DEFLATE history window is always 32 KiB for this format family. */
    size_t peak_decoder_bytes;
    size_t peak_window_bytes;
} gzflow_report;

void gzflow_report_init(gzflow_report *report);
void gzflow_report_free(gzflow_report *report);

typedef gzflow_status (*gzflow_dictionary_provider)(
    void *ctx, uint32_t dictionary_id, const uint8_t **dictionary,
    size_t *dictionary_size);

typedef void (*gzflow_member_callback)(void *ctx,
                                        const gzflow_member_info *member);

typedef struct gzflow_options {
    const uint8_t *dictionary;
    size_t dictionary_size;
    gzflow_dictionary_provider dictionary_provider;
    void *dictionary_ctx;

    /* Non-zero (default when zeroed): verify the complete member and its
       trailer before any sink write.  Requires source.rewind. */
    int strict_verified_publish;

    /* Optional safety limit for one member's decoded length.  Zero means no
       limit. */
    uint64_t max_output_bytes;

    gzflow_member_callback on_member;
    void *member_ctx;
} gzflow_options;

/*
 * Decode a sequence of concatenated gzip and/or zlib members.
 *
 * In strict mode the current member is first decoded with its output
 * discarded and its CRC32/Adler-32 trailer checked.  Only after that does the
 * library rewind the member and stream decoded bytes to sink.  A checksum,
 * truncation or framing failure therefore cannot publish bytes from the bad
 * member.  The decoder keeps only a 32 KiB DEFLATE window plus bounded I/O
 * blocks; it never accumulates a complete output stream.
 */
gzflow_status gzflow_decode(const gzflow_source *source,
                           const gzflow_sink *sink,
                           const gzflow_options *options,
                           gzflow_report *report);

/* Chunked in-memory source used by tests, benchmarks and the CLI's memory
   fixtures.  random_chunks uses a deterministic PRNG and resets its sequence
   on rewind so verification and publication passes see identical cuts. */
typedef struct gzflow_memory_source {
    const uint8_t *data;
    size_t size;
    size_t position;
    size_t chunk_size;
    uint64_t rng_seed;
    uint64_t rng_state;
    int random_chunks;
} gzflow_memory_source;

void gzflow_memory_source_init(gzflow_memory_source *source,
                               const uint8_t *data, size_t size,
                               size_t chunk_size, uint64_t rng_seed,
                               int random_chunks);
gzflow_source gzflow_memory_source_as_source(gzflow_memory_source *source);

#ifdef __cplusplus
}
#endif

#endif
