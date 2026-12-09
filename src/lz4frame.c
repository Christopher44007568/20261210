#include "lz4frame.h"
#include "xxh32.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const lz4f_source *source;
    uint8_t buffer[LZ4F_IO_BUFFER_SIZE];
    size_t position;
    size_t length;
    uint64_t absolute;
    xxh32_t *block_hash;
    int eof;
} Cursor;

typedef struct {
    uint8_t *memory;
    size_t memory_size;
    uint8_t *history;
    size_t history_capacity;
    size_t history_length;
    uint8_t *output;
    size_t output_capacity;
} BlockArena;

typedef struct {
    Cursor *cursor;
    BlockArena *arena;
    uint32_t block_length;
    uint64_t payload_start;
    size_t output_length;
} BlockDecoder;

static void report_set(lz4f_report *report, lz4f_status status,
                       uint64_t offset, const char *format, ...) {
    va_list args;
    report->status = status;
    report->error_offset = offset;
    report->error_frame = report->frames;
    report->error_block = report->blocks;
    if (format == NULL) {
        report->message[0] = '\0';
        return;
    }
    va_start(args, format);
    vsnprintf(report->message, sizeof(report->message), format, args);
    va_end(args);
}

void lz4f_report_init(lz4f_report *report) {
    if (report == NULL)
        return;
    memset(report, 0, sizeof(*report));
    report->status = LZ4F_OK;
}

const char *lz4f_strerror(lz4f_status status) {
    switch (status) {
    case LZ4F_OK:
        return "ok";
    case LZ4F_ERR_TRUNCATED:
        return "truncated LZ4 frame stream";
    case LZ4F_ERR_MAGIC:
        return "invalid frame magic";
    case LZ4F_ERR_FRAME_HEADER:
        return "invalid LZ4 frame header";
    case LZ4F_ERR_HEADER_CHECKSUM:
        return "invalid frame header checksum";
    case LZ4F_ERR_BLOCK_HEADER:
        return "invalid LZ4 block header";
    case LZ4F_ERR_BLOCK_DATA:
        return "invalid LZ4 block data";
    case LZ4F_ERR_BLOCK_CHECKSUM:
        return "invalid block checksum";
    case LZ4F_ERR_CONTENT_CHECKSUM:
        return "invalid content checksum";
    case LZ4F_ERR_OFFSET:
        return "LZ4 match offset out of range";
    case LZ4F_ERR_OUTPUT_LIMIT:
        return "decoded block exceeds declared maximum block size";
    case LZ4F_ERR_SKIPPABLE:
        return "invalid skippable frame";
    case LZ4F_ERR_IO:
        return "input or output I/O error";
    case LZ4F_ERR_ALLOC:
        return "memory allocation failed";
    case LZ4F_ERR_ARGUMENT:
        return "invalid decoder argument";
    case LZ4F_ERR_NO_LZ4_FRAME:
        return "stream contains no LZ4 frame";
    default:
        return "unknown LZ4 frame error";
    }
}

static uint32_t read_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t read_le64(const uint8_t *p) {
    return (uint64_t)read_le32(p) | ((uint64_t)read_le32(p + 4) << 32);
}

static lz4f_status cursor_refill(Cursor *cursor) {
    if (cursor->eof)
        return LZ4F_ERR_TRUNCATED;

    size_t read_count = 0;
    lz4f_status status = cursor->source->read(
        cursor->source->ctx, cursor->buffer, sizeof(cursor->buffer),
        &read_count);
    if (status != LZ4F_OK)
        return status;
    if (read_count > sizeof(cursor->buffer))
        read_count = sizeof(cursor->buffer);

    cursor->position = 0;
    cursor->length = read_count;
    if (read_count == 0)
        cursor->eof = 1;
    return LZ4F_OK;
}

static lz4f_status cursor_read(Cursor *cursor, void *destination, size_t size) {
    uint8_t *out = (uint8_t *)destination;

    while (size > 0) {
        if (cursor->position == cursor->length) {
            lz4f_status status = cursor_refill(cursor);
            if (status != LZ4F_OK)
                return status;
        }

        size_t available = cursor->length - cursor->position;
        size_t take = size < available ? size : available;
        memcpy(out, cursor->buffer + cursor->position, take);
        if (cursor->block_hash != NULL)
            xxh32_update(cursor->block_hash, out, take);

        cursor->position += take;
        cursor->absolute += take;
        out += take;
        size -= take;
    }
    return LZ4F_OK;
}

static lz4f_status cursor_read_u8(Cursor *cursor, uint8_t *value) {
    return cursor_read(cursor, value, 1);
}

static lz4f_status cursor_read_u16(Cursor *cursor, uint16_t *value) {
    uint8_t bytes[2];
    lz4f_status status = cursor_read(cursor, bytes, sizeof(bytes));
    if (status != LZ4F_OK)
        return status;
    *value = (uint16_t)((uint16_t)bytes[0] | ((uint16_t)bytes[1] << 8));
    return LZ4F_OK;
}

static lz4f_status cursor_read_u32(Cursor *cursor, uint32_t *value) {
    uint8_t bytes[4];
    lz4f_status status = cursor_read(cursor, bytes, sizeof(bytes));
    if (status != LZ4F_OK)
        return status;
    *value = read_le32(bytes);
    return LZ4F_OK;
}

static lz4f_status arena_init(BlockArena *arena, uint32_t max_block_size,
                              int linked, size_t dictionary_size,
                              lz4f_report *report) {
    size_t history_capacity =
        (linked || dictionary_size != 0) ? LZ4F_HISTORY_WINDOW : 0;
    size_t memory_size = (size_t)max_block_size + history_capacity;

    memset(arena, 0, sizeof(*arena));
    arena->memory = (uint8_t *)malloc(memory_size);
    if (arena->memory == NULL)
        return LZ4F_ERR_ALLOC;

    arena->memory_size = memory_size;
    arena->history = arena->memory;
    arena->history_capacity = history_capacity;
    arena->history_length = 0;
    arena->output = arena->memory + history_capacity;
    arena->output_capacity = max_block_size;

    uint64_t decoder_bytes = (uint64_t)sizeof(Cursor) + memory_size;
    if (decoder_bytes > report->peak_buffer_bytes)
        report->peak_buffer_bytes = decoder_bytes;
    return LZ4F_OK;
}

static void arena_free(BlockArena *arena) {
    free(arena->memory);
    memset(arena, 0, sizeof(*arena));
}

static void arena_remember_history(BlockArena *arena, const uint8_t *output,
                                   size_t output_length) {
    if (arena->history_capacity == 0 || output_length == 0)
        return;

    size_t copy_length = output_length < arena->history_capacity
                             ? output_length
                             : arena->history_capacity;
    uint8_t *history_tail =
        arena->memory + arena->history_capacity - copy_length;
    memcpy(history_tail, output + output_length - copy_length, copy_length);
    arena->history_length = copy_length;
}

static void arena_load_dictionary(BlockArena *arena, const uint8_t *dictionary,
                                   size_t dictionary_length) {
    if (arena->history_capacity == 0 || dictionary == NULL ||
        dictionary_length == 0)
        return;
    size_t copy_length = dictionary_length < arena->history_capacity
                             ? dictionary_length
                             : arena->history_capacity;
    uint8_t *history_tail =
        arena->memory + arena->history_capacity - copy_length;
    memcpy(history_tail,
           dictionary + dictionary_length - copy_length, copy_length);
    arena->history_length = copy_length;
}

static size_t block_remaining(const BlockDecoder *block) {
    uint64_t consumed = block->cursor->absolute - block->payload_start;
    if (consumed >= block->block_length)
        return 0;
    return (size_t)((uint64_t)block->block_length - consumed);
}

static lz4f_status block_need(const BlockDecoder *block, size_t bytes) {
    return bytes <= block_remaining(block) ? LZ4F_OK : LZ4F_ERR_TRUNCATED;
}

/*
 * LZ4 match copying is a forward recurrence.  The first offset bytes are an
 * already-decoded period; the remaining run is generated by doubling that
 * period.  This preserves overlap semantics without reading uninitialized
 * destination bytes.
 */
static void copy_match(uint8_t *destination, const uint8_t *source,
                       size_t length, uint16_t offset) {
    if (offset == 1) {
        memset(destination, source[0], length);
        return;
    }
    if (length <= offset) {
        memcpy(destination, source, length);
        return;
    }

    memcpy(destination, source, offset);
    size_t copied = offset;
    while (copied < length) {
        size_t take = length - copied;
        if (take > copied)
            take = copied;
        memcpy(destination + copied, destination, take);
        copied += take;
    }
}

static lz4f_status decode_compressed_block(BlockDecoder *block) {
    Cursor *cursor = block->cursor;

    while (cursor->absolute - block->payload_start < block->block_length) {
        uint8_t token;
        if (block_need(block, 1) != LZ4F_OK)
            return LZ4F_ERR_TRUNCATED;
        lz4f_status status = cursor_read_u8(cursor, &token);
        if (status != LZ4F_OK)
            return status;

        size_t literal_length = (token >> 4) & 0x0FU;
        if (literal_length == 15) {
            uint8_t extension;
            do {
                if (block_need(block, 1) != LZ4F_OK)
                    return LZ4F_ERR_TRUNCATED;
                status = cursor_read_u8(cursor, &extension);
                if (status != LZ4F_OK)
                    return status;
                literal_length += extension;
            } while (extension == 255);
        }

        if (literal_length > block_remaining(block))
            return LZ4F_ERR_TRUNCATED;
        if (literal_length >
            block->arena->output_capacity - block->output_length)
            return LZ4F_ERR_OUTPUT_LIMIT;

        status = cursor_read(cursor,
                             block->arena->output + block->output_length,
                             literal_length);
        if (status != LZ4F_OK)
            return status;
        block->output_length += literal_length;

        if (cursor->absolute - block->payload_start == block->block_length)
            return LZ4F_OK;

        uint16_t offset;
        if (block_need(block, 2) != LZ4F_OK)
            return LZ4F_ERR_TRUNCATED;
        status = cursor_read_u16(cursor, &offset);
        if (status != LZ4F_OK)
            return status;
        if (offset == 0)
            return LZ4F_ERR_OFFSET;

        size_t match_length = (size_t)(token & 0x0FU) + 4U;
        if ((token & 0x0FU) == 15) {
            uint8_t extension;
            do {
                if (block_need(block, 1) != LZ4F_OK)
                    return LZ4F_ERR_TRUNCATED;
                status = cursor_read_u8(cursor, &extension);
                if (status != LZ4F_OK)
                    return status;
                match_length += extension;
            } while (extension == 255);
        }

        if (match_length >
            block->arena->output_capacity - block->output_length)
            return LZ4F_ERR_OUTPUT_LIMIT;

        size_t available_history = block->arena->history_length;
        if ((size_t)offset > block->output_length + available_history)
            return LZ4F_ERR_OFFSET;

        uint8_t *destination = block->arena->output + block->output_length;
        const uint8_t *source = destination - offset;
        copy_match(destination, source, match_length, offset);
        block->output_length += match_length;
    }

    return LZ4F_ERR_BLOCK_DATA;
}

static lz4f_status decode_lz4_frame(Cursor *cursor, lz4f_report *report,
                                    const lz4f_options *options,
                                    const lz4f_sink *sink,
                                    uint64_t magic_offset) {
    uint8_t header[16];
    lz4f_status status = cursor_read(cursor, header, 2);
    if (status != LZ4F_OK) {
        report_set(report, status == LZ4F_ERR_TRUNCATED
                                 ? LZ4F_ERR_TRUNCATED
                                 : LZ4F_ERR_IO,
                   cursor->absolute, "truncated frame header at offset %llu",
                   (unsigned long long)cursor->absolute);
        return report->status;
    }

    uint8_t flags = header[0];
    uint8_t block_descriptor = header[1];
    if ((flags & 0xC0U) != 0x40U) {
        report_set(report, LZ4F_ERR_FRAME_HEADER, magic_offset + 4,
                   "unsupported LZ4 frame version in FLG=0x%02x", flags);
        return LZ4F_ERR_FRAME_HEADER;
    }
    if ((flags & 0x02U) != 0) {
        report_set(report, LZ4F_ERR_FRAME_HEADER, magic_offset + 4,
                   "reserved FLG bit is set in FLG=0x%02x", flags);
        return LZ4F_ERR_FRAME_HEADER;
    }
    if ((block_descriptor & 0x8FU) != 0) {
        report_set(report, LZ4F_ERR_FRAME_HEADER, magic_offset + 5,
                   "reserved BD bits are set in BD=0x%02x",
                   block_descriptor);
        return LZ4F_ERR_FRAME_HEADER;
    }

    int independent = (flags & 0x20U) != 0;
    int block_checksums = (flags & 0x10U) != 0;
    int content_size_present = (flags & 0x08U) != 0;
    int content_checksum_present = (flags & 0x04U) != 0;
    int dictionary_id_present = (flags & 0x01U) != 0;
    uint8_t block_max_index = (uint8_t)((block_descriptor >> 4) & 0x07U);
    if (block_max_index < 4 || block_max_index > 7) {
        report_set(report, LZ4F_ERR_FRAME_HEADER, magic_offset + 5,
                   "invalid block maximum size index %u",
                   block_max_index);
        return LZ4F_ERR_FRAME_HEADER;
    }

    uint32_t max_block_size = 65536U << (2U * (block_max_index - 4U));
    size_t header_length = 2;
    if (content_size_present) {
        status = cursor_read(cursor, header + header_length, 8);
        if (status != LZ4F_OK) {
            report_set(report, LZ4F_ERR_TRUNCATED, cursor->absolute,
                       "truncated content size field");
            return LZ4F_ERR_TRUNCATED;
        }
        report->content_size = read_le64(header + 2);
        header_length += 8;
    }
    if (dictionary_id_present) {
        status = cursor_read(cursor, header + header_length, 4);
        if (status != LZ4F_OK) {
            report_set(report, LZ4F_ERR_TRUNCATED, cursor->absolute,
                       "truncated dictionary ID field");
            return LZ4F_ERR_TRUNCATED;
        }
        header_length += 4;
    }

    uint8_t expected_header_checksum;
    uint64_t header_checksum_offset = cursor->absolute;
    status = cursor_read_u8(cursor, &expected_header_checksum);
    if (status != LZ4F_OK) {
        report_set(report, LZ4F_ERR_TRUNCATED, header_checksum_offset,
                   "truncated header checksum");
        return LZ4F_ERR_TRUNCATED;
    }
    uint32_t header_checksum = xxh32(header, header_length, 0);
    uint8_t actual_header_checksum =
        (uint8_t)((header_checksum >> 8) & 0xFFU);
    if (actual_header_checksum != expected_header_checksum) {
        report_set(report, LZ4F_ERR_HEADER_CHECKSUM,
                   header_checksum_offset,
                   "header checksum mismatch: expected 0x%02x, got 0x%02x",
                   expected_header_checksum, actual_header_checksum);
        return LZ4F_ERR_HEADER_CHECKSUM;
    }

    report->max_block_size = max_block_size;
    report->block_max_index = block_max_index;
    report->independent = independent ? 1 : 0;
    report->block_checksums = block_checksums ? 1 : 0;
    report->content_checksums = content_checksum_present ? 1 : 0;
    report->content_size_present = content_size_present ? 1 : 0;

    BlockArena arena;
    size_t dictionary_size =
        options != NULL && options->dictionary != NULL
            ? options->dictionary_size
            : 0;
    status = arena_init(&arena, max_block_size, !independent, dictionary_size,
                        report);
    if (status != LZ4F_OK) {
        report_set(report, LZ4F_ERR_ALLOC, cursor->absolute,
                   "cannot allocate %u-byte block arena",
                   max_block_size);
        return LZ4F_ERR_ALLOC;
    }
    if (dictionary_size != 0)
        arena_load_dictionary(&arena, options->dictionary, dictionary_size);

    xxh32_t content_hash;
    if (content_checksum_present)
        xxh32_init(&content_hash, 0);
    uint64_t frame_index = report->frames;

    for (;;) {
        uint64_t block_header_offset = cursor->absolute;
        uint32_t block_header;
        status = cursor_read_u32(cursor, &block_header);
        if (status != LZ4F_OK) {
            report_set(report, LZ4F_ERR_TRUNCATED, block_header_offset,
                       "truncated block header or missing end marker at "
                       "offset %llu",
                       (unsigned long long)block_header_offset);
            arena_free(&arena);
            return LZ4F_ERR_TRUNCATED;
        }

        if (block_header == 0)
            break;

        int uncompressed = (block_header & 0x80000000U) != 0;
        uint32_t block_length = block_header & 0x7FFFFFFFU;
        if (uncompressed && block_length > max_block_size) {
            report_set(report, LZ4F_ERR_BLOCK_HEADER, block_header_offset,
                       "uncompressed block length %u exceeds max %u",
                       block_length, max_block_size);
            arena_free(&arena);
            return LZ4F_ERR_BLOCK_HEADER;
        }

        xxh32_t block_hash;
        if (block_checksums)
            xxh32_init(&block_hash, 0);
        cursor->block_hash = block_checksums ? &block_hash : NULL;

        uint64_t payload_start = cursor->absolute;
        BlockDecoder block = {
            .cursor = cursor,
            .arena = &arena,
            .block_length = block_length,
            .payload_start = payload_start,
            .output_length = 0,
        };

        if (uncompressed) {
            status = cursor_read(cursor, arena.output, block_length);
            block.output_length = block_length;
        } else {
            status = decode_compressed_block(&block);
        }
        cursor->block_hash = NULL;

        if (status != LZ4F_OK) {
            report_set(report, status, cursor->absolute,
                       "invalid LZ4 block at offset %llu (block %llu): %s",
                       (unsigned long long)payload_start,
                       (unsigned long long)report->blocks,
                       lz4f_strerror(status));
            arena_free(&arena);
            return status;
        }

        if (block_checksums) {
            uint64_t checksum_offset = cursor->absolute;
            uint32_t expected_checksum;
            status = cursor_read_u32(cursor, &expected_checksum);
            if (status != LZ4F_OK) {
                report_set(report, LZ4F_ERR_TRUNCATED, checksum_offset,
                           "truncated block checksum at offset %llu",
                           (unsigned long long)checksum_offset);
                arena_free(&arena);
                return LZ4F_ERR_TRUNCATED;
            }
            uint32_t actual_checksum = xxh32_final(&block_hash);
            report->expected_checksum = expected_checksum;
            report->actual_checksum = actual_checksum;
            if (expected_checksum != actual_checksum) {
                report_set(report, LZ4F_ERR_BLOCK_CHECKSUM,
                           checksum_offset,
                           "block checksum mismatch at offset %llu: "
                           "expected 0x%08x, got 0x%08x",
                           (unsigned long long)checksum_offset,
                           expected_checksum, actual_checksum);
                arena_free(&arena);
                return LZ4F_ERR_BLOCK_CHECKSUM;
            }
        }

        if (content_checksum_present)
            xxh32_update(&content_hash, arena.output, block.output_length);

        lz4f_block_event event;
        memset(&event, 0, sizeof(event));
        event.frame_index = frame_index;
        event.block_index = report->blocks;
        event.header_offset = block_header_offset;
        event.compressed_size = block_length;
        event.decoded_size = (uint32_t)block.output_length;
        event.block_max_index = block_max_index;
        event.independent = (uint8_t)independent;
        event.uncompressed = (uint8_t)uncompressed;
        event.block_checksum_present = (uint8_t)block_checksums;

        if (options != NULL && options->on_block != NULL) {
            status = options->on_block(options->block_ctx, &event);
            if (status != LZ4F_OK) {
                if (report->status == LZ4F_OK)
                    report_set(report, status, block_header_offset,
                               "block callback failed");
                arena_free(&arena);
                return status;
            }
        }

        /*
         * The block has been fully decoded and every present block checksum
         * has passed.  Publish it exactly once at this point.
         */
        if (sink != NULL && sink->write != NULL) {
            status = sink->write(sink->ctx, arena.output,
                                  block.output_length);
            if (status != LZ4F_OK) {
                report_set(report, status, cursor->absolute,
                           "output sink failed while publishing block %llu",
                           (unsigned long long)report->blocks);
                arena_free(&arena);
                return status;
            }
        }

        report->output_bytes += block.output_length;
        report->blocks += 1;
        if (!independent) {
            arena_remember_history(&arena, arena.output,
                                   block.output_length);
        } else if (dictionary_size != 0) {
            /* Independent blocks all use the same external dictionary. */
            arena_load_dictionary(&arena, options->dictionary,
                                  dictionary_size);
        }
    }

    if (content_checksum_present) {
        uint64_t checksum_offset = cursor->absolute;
        uint32_t expected_checksum;
        status = cursor_read_u32(cursor, &expected_checksum);
        if (status != LZ4F_OK) {
            report_set(report, LZ4F_ERR_TRUNCATED, checksum_offset,
                       "truncated content checksum after end marker at "
                       "offset %llu", (unsigned long long)checksum_offset);
            arena_free(&arena);
            return LZ4F_ERR_TRUNCATED;
        }
        uint32_t actual_checksum = xxh32_final(&content_hash);
        report->expected_checksum = expected_checksum;
        report->actual_checksum = actual_checksum;
        if (expected_checksum != actual_checksum) {
            report_set(report, LZ4F_ERR_CONTENT_CHECKSUM, checksum_offset,
                       "content checksum mismatch at offset %llu: "
                       "expected 0x%08x, got 0x%08x",
                       (unsigned long long)checksum_offset,
                       expected_checksum, actual_checksum);
            arena_free(&arena);
            return LZ4F_ERR_CONTENT_CHECKSUM;
        }
    }

    if (content_size_present && report->output_bytes != report->content_size) {
        report_set(report, LZ4F_ERR_FRAME_HEADER, magic_offset + 6,
                   "content size mismatch: header says %llu, decoded %llu",
                   (unsigned long long)report->content_size,
                   (unsigned long long)report->output_bytes);
        arena_free(&arena);
        return LZ4F_ERR_FRAME_HEADER;
    }

    arena_free(&arena);
    report->frames += 1;
    return LZ4F_OK;
}

static lz4f_status decode_skippable_frame(Cursor *cursor,
                                         lz4f_report *report,
                                         uint64_t magic_offset,
                                         uint32_t magic) {
    uint32_t payload_length;
    uint64_t length_offset = cursor->absolute;
    lz4f_status status = cursor_read_u32(cursor, &payload_length);
    if (status != LZ4F_OK) {
        report_set(report, LZ4F_ERR_TRUNCATED, length_offset,
                   "truncated skippable frame length at offset %llu",
                   (unsigned long long)length_offset);
        return LZ4F_ERR_TRUNCATED;
    }

    uint8_t scratch[4096];
    uint64_t remaining = payload_length;
    while (remaining > 0) {
        size_t take = remaining < sizeof(scratch) ? (size_t)remaining
                                                 : sizeof(scratch);
        status = cursor_read(cursor, scratch, take);
        if (status != LZ4F_OK) {
            report_set(report, LZ4F_ERR_SKIPPABLE, cursor->absolute,
                       "truncated skippable payload for magic 0x%08x "
                       "starting at offset %llu",
                       magic, (unsigned long long)magic_offset);
            return LZ4F_ERR_SKIPPABLE;
        }
        remaining -= take;
    }

    report->skippable_frames += 1;
    return LZ4F_OK;
}

lz4f_status lz4f_decode(const lz4f_source *source,
                        const lz4f_sink *sink,
                        const lz4f_options *options,
                        lz4f_report *report) {
    if (report == NULL || source == NULL || source->read == NULL)
        return LZ4F_ERR_ARGUMENT;

    lz4f_report_init(report);
    if (sink != NULL && sink->write == NULL)
        return LZ4F_ERR_ARGUMENT;

    Cursor cursor;
    memset(&cursor, 0, sizeof(cursor));
    cursor.source = source;
    report->peak_buffer_bytes = sizeof(Cursor);

    int require_lz4_frame = options == NULL ||
                            options->require_lz4_frame != 0;

    for (;;) {
        uint64_t magic_offset = cursor.absolute;
        uint32_t magic;
        lz4f_status status = cursor_read_u32(&cursor, &magic);
        if (status == LZ4F_ERR_TRUNCATED) {
            if (cursor.absolute == magic_offset && report->frames > 0)
                break;
            if (cursor.absolute == magic_offset && !require_lz4_frame &&
                report->skippable_frames > 0)
                break;
            report_set(report, LZ4F_ERR_TRUNCATED, magic_offset,
                       "truncated frame magic at offset %llu",
                       (unsigned long long)magic_offset);
            report->bytes_consumed = cursor.absolute;
            return LZ4F_ERR_TRUNCATED;
        }
        if (status != LZ4F_OK) {
            report_set(report, LZ4F_ERR_IO, cursor.absolute,
                       "source read failed at offset %llu",
                       (unsigned long long)cursor.absolute);
            report->bytes_consumed = cursor.absolute;
            return status;
        }

        if (magic == LZ4F_MAGIC_NUMBER) {
            status = decode_lz4_frame(&cursor, report, options, sink,
                                      magic_offset);
            if (status != LZ4F_OK) {
                report->bytes_consumed = cursor.absolute;
                return status;
            }
        } else if (magic >= LZ4F_SKIPPABLE_MAGIC_BASE &&
                   magic <= LZ4F_SKIPPABLE_MAGIC_MAX) {
            status = decode_skippable_frame(&cursor, report, magic_offset,
                                            magic);
            if (status != LZ4F_OK) {
                report->bytes_consumed = cursor.absolute;
                return status;
            }
        } else {
            report_set(report, LZ4F_ERR_MAGIC, magic_offset,
                       "unknown frame magic 0x%08x at offset %llu", magic,
                       (unsigned long long)magic_offset);
            report->bytes_consumed = cursor.absolute;
            return LZ4F_ERR_MAGIC;
        }

        report->bytes_consumed = cursor.absolute;
    }

    if (report->frames == 0 && require_lz4_frame) {
        report_set(report, LZ4F_ERR_NO_LZ4_FRAME, 0,
                   "input contains skippable frames but no LZ4 frame");
        report->bytes_consumed = cursor.absolute;
        return LZ4F_ERR_NO_LZ4_FRAME;
    }

    report->status = LZ4F_OK;
    report->bytes_consumed = cursor.absolute;
    return LZ4F_OK;
}
