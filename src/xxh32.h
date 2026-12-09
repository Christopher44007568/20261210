#ifndef LZ4F_XXH32_H
#define LZ4F_XXH32_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t state[4];
    uint64_t total_length;
    uint8_t buffer[16];
    size_t buffered;
} xxh32_t;

static inline uint32_t xxh32_rotl(uint32_t value, int bits) {
    return (value << bits) | (value >> (32 - bits));
}

static inline uint32_t xxh32_read_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline void xxh32_init(xxh32_t *hash, uint32_t seed) {
    hash->state[0] = seed + 0x9E3779B1U + 0x85EBCA77U;
    hash->state[1] = seed + 0x85EBCA77U;
    hash->state[2] = seed;
    hash->state[3] = seed - 0x9E3779B1U;
    hash->total_length = 0;
    hash->buffered = 0;
}

static inline uint32_t xxh32_round(uint32_t acc, uint32_t lane) {
    acc += lane * 0x85EBCA77U;
    acc = xxh32_rotl(acc, 13);
    acc *= 0x9E3779B1U;
    return acc;
}

static inline void xxh32_update(xxh32_t *hash, const void *data, size_t length) {
    const uint8_t *p = (const uint8_t *)data;
    hash->total_length += (uint64_t)length;

    if (hash->buffered + length < sizeof(hash->buffer)) {
        for (size_t i = 0; i < length; ++i)
            hash->buffer[hash->buffered + i] = p[i];
        hash->buffered += length;
        return;
    }

    if (hash->buffered != 0) {
        size_t need = sizeof(hash->buffer) - hash->buffered;
        for (size_t i = 0; i < need; ++i)
            hash->buffer[hash->buffered + i] = p[i];
        hash->state[0] = xxh32_round(hash->state[0],
                                     xxh32_read_le32(hash->buffer));
        hash->state[1] = xxh32_round(hash->state[1],
                                     xxh32_read_le32(hash->buffer + 4));
        hash->state[2] = xxh32_round(hash->state[2],
                                     xxh32_read_le32(hash->buffer + 8));
        hash->state[3] = xxh32_round(hash->state[3],
                                     xxh32_read_le32(hash->buffer + 12));
        p += need;
        length -= need;
        hash->buffered = 0;
    }

    while (length >= 16) {
        hash->state[0] = xxh32_round(hash->state[0], xxh32_read_le32(p));
        hash->state[1] = xxh32_round(hash->state[1], xxh32_read_le32(p + 4));
        hash->state[2] = xxh32_round(hash->state[2], xxh32_read_le32(p + 8));
        hash->state[3] = xxh32_round(hash->state[3], xxh32_read_le32(p + 12));
        p += 16;
        length -= 16;
    }

    for (size_t i = 0; i < length; ++i)
        hash->buffer[i] = p[i];
    hash->buffered = length;
}

static inline uint32_t xxh32_final(const xxh32_t *hash) {
    uint32_t h;
    if (hash->total_length >= 16) {
        h = xxh32_rotl(hash->state[0], 1) +
            xxh32_rotl(hash->state[1], 7) +
            xxh32_rotl(hash->state[2], 12) +
            xxh32_rotl(hash->state[3], 18);
    } else {
        h = hash->state[2] + 0x165667B1U;
    }

    h += (uint32_t)hash->total_length;
    const uint8_t *p = hash->buffer;
    size_t remaining = hash->buffered;
    while (remaining >= 4) {
        h += xxh32_read_le32(p) * 0xC2B2AE3DU;
        p += 4;
        remaining -= 4;
        h = xxh32_rotl(h, 17) * 0x27D4EB2FU;
    }
    while (remaining > 0) {
        h += p[0] * 0x165667B1U;
        p += 1;
        --remaining;
        h = xxh32_rotl(h, 11) * 0x9E3779B1U;
    }

    h ^= h >> 15;
    h *= 0x85EBCA77U;
    h ^= h >> 13;
    h *= 0xC2B2AE3DU;
    h ^= h >> 16;
    return h;
}

static inline uint32_t xxh32(const void *data, size_t length, uint32_t seed) {
    xxh32_t hash;
    xxh32_init(&hash, seed);
    xxh32_update(&hash, data, length);
    return xxh32_final(&hash);
}

#endif
