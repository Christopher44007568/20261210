#ifndef GZFLOW_FIXTURE_H
#define GZFLOW_FIXTURE_H

#include "gzflow_zlib.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if defined(__GNUC__)
#pragma GCC diagnostic ignored "-Wunused-function"
#endif

typedef struct GzBuffer {
    uint8_t *data;
    size_t length;
    size_t capacity;
} GzBuffer;

static void gz_buffer_init(GzBuffer *buffer) {
    memset(buffer, 0, sizeof(*buffer));
}

static void gz_buffer_free(GzBuffer *buffer) {
    free(buffer->data);
    memset(buffer, 0, sizeof(*buffer));
}

static int gz_buffer_reserve(GzBuffer *buffer, size_t additional) {
    if (buffer->length + additional <= buffer->capacity)
        return 1;
    size_t capacity = buffer->capacity == 0 ? 64 : buffer->capacity;
    while (capacity < buffer->length + additional)
        capacity *= 2;
    uint8_t *data = realloc(buffer->data, capacity);
    if (data == NULL)
        return 0;
    buffer->data = data;
    buffer->capacity = capacity;
    return 1;
}

static int gz_buffer_append(GzBuffer *buffer, const void *data, size_t length) {
    if (!gz_buffer_reserve(buffer, length))
        return 0;
    memcpy(buffer->data + buffer->length, data, length);
    buffer->length += length;
    return 1;
}

static int gz_buffer_append_u8(GzBuffer *buffer, uint8_t value) {
    return gz_buffer_append(buffer, &value, 1);
}

static int gz_buffer_append_le32(GzBuffer *buffer, uint32_t value) {
    uint8_t bytes[4] = {(uint8_t)value, (uint8_t)(value >> 8),
                        (uint8_t)(value >> 16), (uint8_t)(value >> 24)};
    return gz_buffer_append(buffer, bytes, sizeof(bytes));
}

static int gz_buffer_append_be32(GzBuffer *buffer, uint32_t value) {
    uint8_t bytes[4] = {(uint8_t)(value >> 24), (uint8_t)(value >> 16),
                        (uint8_t)(value >> 8), (uint8_t)value};
    return gz_buffer_append(buffer, bytes, sizeof(bytes));
}

static uint32_t gz_fixture_crc32(const uint8_t *data, size_t length) {
    static uint32_t table[256];
    static int ready;
    if (!ready) {
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t value = i;
            for (int bit = 0; bit < 8; ++bit)
                value = (value & 1U) ? 0xEDB88320U ^ (value >> 1)
                                      : value >> 1;
            table[i] = value;
        }
        ready = 1;
    }
    uint32_t crc = 0xFFFFFFFFU;
    for (size_t i = 0; i < length; ++i)
        crc = table[(crc ^ data[i]) & 0xFFU] ^ (crc >> 8);
    return crc ^ 0xFFFFFFFFU;
}

static uint32_t gz_fixture_adler32(const uint8_t *data, size_t length) {
    uint32_t a = 1;
    uint32_t b = 0;
    for (size_t i = 0; i < length; ++i) {
        a += data[i];
        b += a;
        a %= 65521U;
        b %= 65521U;
    }
    return (b << 16) | a;
}

static int gz_fixture_deflate(const uint8_t *input, size_t input_length,
                              int level, int window_bits,
                              const uint8_t *dictionary,
                              size_t dictionary_length, GzBuffer *output) {
    gz_zlib_stream stream;
    memset(&stream, 0, sizeof(stream));
    int status = deflateInit2_(&stream, level, GZ_ZLIB_DEFLATED, window_bits,
                               8, GZ_ZLIB_DEFAULT_STRATEGY, "1.3.0",
                               (int)sizeof(stream));
    if (status != GZ_ZLIB_OK)
        return 0;

    if (dictionary != NULL && dictionary_length > 0) {
        status = deflateSetDictionary(&stream, dictionary,
                                      (gz_zlib_u_int)dictionary_length);
        if (status != GZ_ZLIB_OK) {
            deflateEnd(&stream);
            return 0;
        }
    }

    stream.next_in = input;
    stream.avail_in = (gz_zlib_u_int)input_length;
    uint8_t block[16384];
    int finished = 0;

    for (;;) {
        stream.next_out = block;
        stream.avail_out = sizeof(block);
        status = deflate(&stream, GZ_ZLIB_FINISH);
        size_t produced = sizeof(block) - stream.avail_out;
        if (produced != 0 && !gz_buffer_append(output, block, produced)) {
            deflateEnd(&stream);
            return 0;
        }
        if (status == GZ_ZLIB_STREAM_END) {
            finished = 1;
            break;
        }
        if (status != GZ_ZLIB_OK)
            break;
    }

    deflateEnd(&stream);
    return finished;
}

static int gz_fixture_make_gzip(const uint8_t *payload, size_t payload_length,
                                int level, GzBuffer *output) {
    static const uint8_t header[10] = {
        0x1F, 0x8B, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x03};
    if (!gz_buffer_append(output, header, sizeof(header)))
        return 0;

    GzBuffer raw;
    gz_buffer_init(&raw);
    int ok = gz_fixture_deflate(payload, payload_length, level, -15, NULL, 0,
                                &raw);
    if (ok)
        ok = gz_buffer_append(output, raw.data, raw.length);
    gz_buffer_free(&raw);
    if (!ok)
        return 0;

    if (!gz_buffer_append_le32(output, gz_fixture_crc32(payload,
                                                       payload_length)) ||
        !gz_buffer_append_le32(output, (uint32_t)payload_length))
        return 0;
    return 1;
}

static int gz_fixture_make_zlib(const uint8_t *payload,
                                size_t payload_length, int level,
                                GzBuffer *output) {
    return gz_fixture_deflate(payload, payload_length, level, 15, NULL, 0,
                              output);
}

static int gz_fixture_make_zlib_dictionary(const uint8_t *payload,
                                          size_t payload_length,
                                          const uint8_t *dictionary,
                                          size_t dictionary_length,
                                          GzBuffer *output) {
    GzBuffer raw;
    gz_buffer_init(&raw);
    int ok = gz_fixture_deflate(payload, payload_length,
                                GZ_ZLIB_DEFAULT_COMPRESSION, -15, dictionary,
                                dictionary_length, &raw);
    if (!ok) {
        gz_buffer_free(&raw);
        return 0;
    }

    uint8_t cmf = 0x78;
    uint8_t flags_high = (uint8_t)((2U << 6) | 0x20U);
    uint8_t flg = 0;
    for (uint32_t check = 0; check < 32; ++check) {
        uint8_t candidate = (uint8_t)(flags_high | check);
        if (((uint32_t)cmf * 256U + candidate) % 31U == 0) {
            flg = candidate;
            break;
        }
    }
    if (flg == 0) {
        gz_buffer_free(&raw);
        return 0;
    }

    ok = gz_buffer_append_u8(output, cmf) &&
         gz_buffer_append_u8(output, flg) &&
         gz_buffer_append_be32(output,
                               gz_fixture_adler32(dictionary,
                                                  dictionary_length)) &&
         gz_buffer_append(output, raw.data, raw.length) &&
         gz_buffer_append_be32(output,
                               gz_fixture_adler32(payload, payload_length));
    gz_buffer_free(&raw);
    return ok;
}

static int gz_fixture_concat(const GzBuffer *parts, size_t part_count,
                             GzBuffer *output) {
    for (size_t i = 0; i < part_count; ++i) {
        if (!gz_buffer_append(output, parts[i].data, parts[i].length))
            return 0;
    }
    return 1;
}

#endif
