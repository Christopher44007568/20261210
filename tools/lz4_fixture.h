#ifndef LZ4_FIXTURE_H
#define LZ4_FIXTURE_H

#include "../src/xxh32.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if defined(__GNUC__) || defined(__clang__)
#define LZ4_FIXTURE_UNUSED __attribute__((unused))
#else
#define LZ4_FIXTURE_UNUSED
#endif

typedef struct {
    uint8_t *data;
    size_t length;
    size_t capacity;
} ByteBuffer;

static void bb_free(ByteBuffer *buffer) {
    free(buffer->data);
    memset(buffer, 0, sizeof(*buffer));
}

static int bb_reserve(ByteBuffer *buffer, size_t extra) {
    if (buffer->length + extra <= buffer->capacity)
        return 1;
    size_t capacity = buffer->capacity ? buffer->capacity : 4096;
    while (capacity < buffer->length + extra)
        capacity *= 2;
    uint8_t *data = (uint8_t *)realloc(buffer->data, capacity);
    if (data == NULL)
        return 0;
    buffer->data = data;
    buffer->capacity = capacity;
    return 1;
}

static int bb_append(ByteBuffer *buffer, const void *data, size_t length) {
    if (!bb_reserve(buffer, length))
        return 0;
    memcpy(buffer->data + buffer->length, data, length);
    buffer->length += length;
    return 1;
}

static int bb_u8(ByteBuffer *buffer, uint8_t value) {
    return bb_append(buffer, &value, 1);
}

static int bb_u16le(ByteBuffer *buffer, uint16_t value) {
    uint8_t bytes[2] = {(uint8_t)value, (uint8_t)(value >> 8)};
    return bb_append(buffer, bytes, sizeof(bytes));
}

static int bb_u32le(ByteBuffer *buffer, uint32_t value) {
    uint8_t bytes[4] = {
        (uint8_t)value, (uint8_t)(value >> 8),
        (uint8_t)(value >> 16), (uint8_t)(value >> 24)};
    return bb_append(buffer, bytes, sizeof(bytes));
}

static LZ4_FIXTURE_UNUSED int bb_u64le(ByteBuffer *buffer, uint64_t value) {
    uint8_t bytes[8];
    for (int i = 0; i < 8; ++i)
        bytes[i] = (uint8_t)(value >> (8 * i));
    return bb_append(buffer, bytes, sizeof(bytes));
}

static void bb_emit_extension(ByteBuffer *buffer, size_t value) {
    while (value >= 255) {
        bb_u8(buffer, 255);
        value -= 255;
    }
    bb_u8(buffer, (uint8_t)value);
}

/*
 * A small deterministic greedy LZ4 block encoder for tests and benchmarks.
 * It is not part of the decoder library and is not optimized for compression
 * ratio; it produces valid independent LZ4 block sequences.
 */
static int lz4_fixture_encode_block(const uint8_t *input, size_t length,
                                    ByteBuffer *output) {
    uint32_t *table = (uint32_t *)calloc(65536, sizeof(uint32_t));
    if (table == NULL)
        return 0;

    size_t literal_start = 0;
    size_t position = 0;
    int ok = 1;

    while (position < length) {
        uint32_t candidate_position = 0;
        int has_match = 0;
        if (position + 4 <= length) {
            uint32_t word = xxh32_read_le32(input + position);
            uint32_t hash = (word * 2654435761U) >> 16;
            uint32_t stored = table[hash];
            table[hash] = (uint32_t)(position + 1);
            if (stored != 0) {
                size_t candidate = (size_t)stored - 1;
                if (position - candidate <= 65535 &&
                    memcmp(input + candidate, input + position, 4) == 0) {
                    candidate_position = (uint32_t)candidate;
                    has_match = 1;
                }
            }
        }

        if (!has_match) {
            ++position;
            continue;
        }

        size_t candidate = candidate_position;
        size_t match_length = 4;
        while (position + match_length < length &&
               candidate + match_length < length &&
               input[position + match_length] ==
                   input[candidate + match_length]) {
            ++match_length;
        }

        size_t literal_length = position - literal_start;
        uint8_t token = 0;
        if (literal_length >= 15)
            token |= 0xF0U;
        else
            token |= (uint8_t)(literal_length << 4);
        if (match_length - 4 >= 15)
            token |= 0x0FU;
        else
            token |= (uint8_t)(match_length - 4);

        ok &= bb_u8(output, token);
        if (literal_length >= 15)
            bb_emit_extension(output, literal_length - 15);
        ok &= bb_append(output, input + literal_start, literal_length);
        ok &= bb_u16le(output, (uint16_t)(position - candidate));
        if (match_length - 4 >= 15)
            bb_emit_extension(output, match_length - 19);

        position += match_length;
        literal_start = position;
    }

    size_t literal_length = length - literal_start;
    uint8_t final_token =
        literal_length >= 15 ? 0xF0U : (uint8_t)(literal_length << 4);
    ok &= bb_u8(output, final_token);
    if (literal_length >= 15)
        bb_emit_extension(output, literal_length - 15);
    ok &= bb_append(output, input + literal_start, literal_length);

    free(table);
    return ok;
}

typedef struct {
    ByteBuffer output;
    xxh32_t content_hash;
    int has_content_checksum;
    int block_checksums;
} FrameWriter;

static void frame_writer_begin(FrameWriter *writer, uint8_t block_max_index,
                               int independent, int block_checksums,
                               int content_checksum, int include_content_size,
                               uint64_t content_size) {
    memset(writer, 0, sizeof(*writer));
    writer->block_checksums = block_checksums;
    writer->has_content_checksum = content_checksum;
    if (content_checksum)
        xxh32_init(&writer->content_hash, 0);

    uint8_t flags = 0x40U;
    if (independent)
        flags |= 0x20U;
    if (block_checksums)
        flags |= 0x10U;
    if (include_content_size)
        flags |= 0x08U;
    if (content_checksum)
        flags |= 0x04U;
    uint8_t block_descriptor = (uint8_t)((block_max_index & 0x07U) << 4);

    uint8_t header[16];
    size_t header_length = 2;
    header[0] = flags;
    header[1] = block_descriptor;
    if (include_content_size) {
        for (int i = 0; i < 8; ++i)
            header[header_length++] = (uint8_t)(content_size >> (8 * i));
    }

    bb_u32le(&writer->output, LZ4F_MAGIC_NUMBER);
    bb_append(&writer->output, header, 2);
    if (include_content_size)
        bb_append(&writer->output, header + 2, 8);
    uint8_t header_checksum =
        (uint8_t)((xxh32(header, header_length, 0) >> 8) & 0xFFU);
    bb_u8(&writer->output, header_checksum);
}

static void frame_writer_write_block_payload(FrameWriter *writer,
                                             const uint8_t *payload,
                                             size_t payload_length,
                                             int uncompressed,
                                             const uint8_t *decoded,
                                             size_t decoded_length) {
    uint32_t header = uncompressed ? 0x80000000U : 0;
    header |= (uint32_t)payload_length;
    bb_u32le(&writer->output, header);
    bb_append(&writer->output, payload, payload_length);

    if (writer->block_checksums) {
        uint32_t checksum = xxh32(payload, payload_length, 0);
        bb_u32le(&writer->output, checksum);
    }
    if (writer->has_content_checksum)
        xxh32_update(&writer->content_hash, decoded, decoded_length);
}

static int frame_writer_add_raw_block(FrameWriter *writer,
                                     const uint8_t *raw, size_t length) {
    ByteBuffer compressed = {0};
    int encoded = lz4_fixture_encode_block(raw, length, &compressed);
    if (!encoded) {
        bb_free(&compressed);
        return 0;
    }

    if (compressed.length >= length) {
        frame_writer_write_block_payload(writer, raw, length, 1, raw, length);
    } else {
        frame_writer_write_block_payload(writer, compressed.data,
                                         compressed.length, 0, raw, length);
    }
    bb_free(&compressed);
    return 1;
}

static void frame_writer_finish(FrameWriter *writer) {
    bb_u32le(&writer->output, 0);
    if (writer->has_content_checksum)
        bb_u32le(&writer->output, xxh32_final(&writer->content_hash));
}

static LZ4_FIXTURE_UNUSED int frame_writer_skippable(
        ByteBuffer *output, uint8_t magic_index,
        const void *payload, size_t payload_length) {
    if (magic_index > 15)
        return 0;
    if (!bb_u32le(output, LZ4F_SKIPPABLE_MAGIC_BASE | magic_index))
        return 0;
    if (!bb_u32le(output, (uint32_t)payload_length))
        return 0;
    return bb_append(output, payload, payload_length);
}

#endif
