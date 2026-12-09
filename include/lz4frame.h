#ifndef LZ4FRAME_H
#define LZ4FRAME_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define LZ4F_MAGIC_NUMBER 0x184D2204U
#define LZ4F_SKIPPABLE_MAGIC_BASE 0x184D2A50U
#define LZ4F_SKIPPABLE_MAGIC_MAX 0x184D2A5FU
#define LZ4F_HISTORY_WINDOW 65536U
#define LZ4F_IO_BUFFER_SIZE 65536U

typedef enum {
    LZ4F_OK = 0,
    LZ4F_ERR_TRUNCATED = 1,
    LZ4F_ERR_MAGIC = 2,
    LZ4F_ERR_FRAME_HEADER = 3,
    LZ4F_ERR_HEADER_CHECKSUM = 4,
    LZ4F_ERR_BLOCK_HEADER = 5,
    LZ4F_ERR_BLOCK_DATA = 6,
    LZ4F_ERR_BLOCK_CHECKSUM = 7,
    LZ4F_ERR_CONTENT_CHECKSUM = 8,
    LZ4F_ERR_OFFSET = 9,
    LZ4F_ERR_OUTPUT_LIMIT = 10,
    LZ4F_ERR_SKIPPABLE = 11,
    LZ4F_ERR_IO = 12,
    LZ4F_ERR_ALLOC = 13,
    LZ4F_ERR_ARGUMENT = 14,
    LZ4F_ERR_NO_LZ4_FRAME = 15
} lz4f_status;

typedef struct lz4f_source {
    void *ctx;
    lz4f_status (*read)(void *ctx, uint8_t *dst, size_t capacity,
                        size_t *read_count);
} lz4f_source;

typedef struct lz4f_sink {
    void *ctx;
    lz4f_status (*write)(void *ctx, const uint8_t *data, size_t size);
} lz4f_sink;

typedef struct lz4f_block_event {
    uint64_t frame_index;
    uint64_t block_index;
    uint64_t header_offset;
    uint32_t compressed_size;
    uint32_t decoded_size;
    uint8_t block_max_index;
    uint8_t independent;
    uint8_t uncompressed;
    uint8_t block_checksum_present;
} lz4f_block_event;

typedef lz4f_status (*lz4f_block_callback)(void *ctx,
                                          const lz4f_block_event *event);

typedef struct lz4f_options {
    lz4f_block_callback on_block;
    void *block_ctx;
    int require_lz4_frame;
    const uint8_t *dictionary;
    size_t dictionary_size;
} lz4f_options;

typedef struct lz4f_report {
    lz4f_status status;
    char message[192];

    uint64_t bytes_consumed;
    uint64_t output_bytes;
    uint64_t frames;
    uint64_t blocks;
    uint64_t skippable_frames;
    uint64_t peak_buffer_bytes;

    uint32_t max_block_size;
    uint8_t block_max_index;
    uint8_t independent;
    uint8_t block_checksums;
    uint8_t content_checksums;
    uint8_t content_size_present;
    uint64_t content_size;

    uint64_t error_frame;
    uint64_t error_block;
    uint64_t error_offset;
    uint32_t expected_checksum;
    uint32_t actual_checksum;
} lz4f_report;

void lz4f_report_init(lz4f_report *report);
const char *lz4f_strerror(lz4f_status status);

/*
 * Decode a sequence of LZ4 frames and skippable frames from a bounded,
 * chunk-independent source.  Each verified LZ4 block is published exactly
 * once through options->on_block and then sink->write.  The decoder never
 * stores a complete input file or complete decoded stream.
 */
lz4f_status lz4f_decode(const lz4f_source *source,
                        const lz4f_sink *sink,
                        const lz4f_options *options,
                        lz4f_report *report);

#ifdef __cplusplus
}
#endif

#endif
