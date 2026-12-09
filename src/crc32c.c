#include "crc32c_stream.h"

#include <string.h>

#include "crc32c_table.h"

#if (defined(__x86_64__) || defined(_M_X64)) && !defined(CRC32C_NO_HARDWARE)
#include <nmmintrin.h>
#define CRC32C_X86_SSE42 1
#endif

static uint32_t crc32c_load_le16(const uint8_t *pointer) {
    return (uint32_t)pointer[0] | ((uint32_t)pointer[1] << 8);
}

static uint32_t crc32c_load_le32(const uint8_t *pointer) {
    return (uint32_t)pointer[0]
         | ((uint32_t)pointer[1] << 8)
         | ((uint32_t)pointer[2] << 16)
         | ((uint32_t)pointer[3] << 24);
}

static uint64_t crc32c_load_le64(const uint8_t *pointer) {
    uint64_t value = 0;
    for (size_t index = 0; index < 8; ++index) {
        value |= (uint64_t)pointer[index] << (8 * index);
    }
    return value;
}

static void crc32c_store_le16(uint8_t *pointer, uint32_t value) {
    pointer[0] = (uint8_t)(value & 0xFFU);
    pointer[1] = (uint8_t)((value >> 8) & 0xFFU);
}

static void crc32c_store_le32(uint8_t *pointer, uint32_t value) {
    pointer[0] = (uint8_t)(value & 0xFFU);
    pointer[1] = (uint8_t)((value >> 8) & 0xFFU);
    pointer[2] = (uint8_t)((value >> 16) & 0xFFU);
    pointer[3] = (uint8_t)((value >> 24) & 0xFFU);
}

static void crc32c_store_le64(uint8_t *pointer, uint64_t value) {
    for (size_t index = 0; index < 8; ++index) {
        pointer[index] = (uint8_t)((value >> (8 * index)) & 0xFFU);
    }
}

#if defined(CRC32C_X86_SSE42)
#if defined(__GNUC__)
__attribute__((target("sse4.2"), noinline))
#endif
static uint32_t crc32c_hardware_update(uint32_t raw_state,
                                      const uint8_t *data,
                                      size_t length) {
    uint64_t crc = raw_state;
    size_t offset = 0;

    while (offset + 8 <= length) {
        uint64_t word;
        memcpy(&word, data + offset, sizeof(word));
        crc = _mm_crc32_u64(crc, word);
        offset += 8;
    }

    if (offset + 4 <= length) {
        uint32_t word;
        memcpy(&word, data + offset, sizeof(word));
        crc = _mm_crc32_u32((uint32_t)crc, word);
        offset += 4;
    }

    if (offset + 2 <= length) {
        uint16_t word;
        memcpy(&word, data + offset, sizeof(word));
        crc = _mm_crc32_u16((uint32_t)crc, word);
        offset += 2;
    }

    while (offset < length) {
        crc = _mm_crc32_u8((uint32_t)crc, data[offset]);
        ++offset;
    }

    return (uint32_t)crc;
}
#endif

static uint32_t crc32c_table_update(uint32_t raw_state,
                                    const uint8_t *data,
                                    size_t length) {
    uint32_t crc = raw_state;
    for (size_t offset = 0; offset < length; ++offset) {
        uint8_t index = (uint8_t)(crc ^ data[offset]);
        crc = (crc >> 8) ^ CRC32C_TABLE[index];
    }
    return crc;
}

int crc32c_hardware_supported(void) {
#if defined(CRC32C_X86_SSE42) && defined(__GNUC__)
    __builtin_cpu_init();
    return __builtin_cpu_supports("sse4.2") ? 1 : 0;
#else
    return 0;
#endif
}

uint32_t crc32c_raw_initial(void) {
    return CRC32C_RAW_INITIAL;
}

uint32_t crc32c_raw_update(uint32_t raw_state,
                          const void *data,
                          size_t length) {
    if (length == 0) {
        return raw_state;
    }
    if (data == NULL) {
        return raw_state;
    }

    const uint8_t *bytes = (const uint8_t *)data;
    if (crc32c_hardware_supported()) {
#if defined(CRC32C_X86_SSE42)
        return crc32c_hardware_update(raw_state, bytes, length);
#else
        return crc32c_table_update(raw_state, bytes, length);
#endif
    }
    return crc32c_table_update(raw_state, bytes, length);
}

uint32_t crc32c_raw_final(uint32_t raw_state) {
    return raw_state ^ CRC32C_FINAL_XOR;
}

crc32c_checksum_t crc32c_compute(const void *data, size_t length) {
    return crc32c_raw_final(
        crc32c_raw_update(crc32c_raw_initial(), data, length));
}

const char *crc32c_status_string(crc32c_status_t status) {
    switch (status) {
        case CRC32C_OK:
            return "ok";
        case CRC32C_ERR_ARGUMENT:
            return "invalid argument";
        case CRC32C_ERR_STATE:
            return "invalid stream state";
        case CRC32C_ERR_CHECKPOINT_SIZE:
            return "invalid checkpoint size";
        case CRC32C_ERR_CHECKPOINT_MAGIC:
            return "invalid checkpoint magic";
        case CRC32C_ERR_CHECKPOINT_VERSION:
            return "unsupported checkpoint version";
        case CRC32C_ERR_CHECKPOINT_CHECKSUM:
            return "checkpoint checksum mismatch";
        case CRC32C_ERR_CHECKPOINT_FORMAT:
            return "invalid checkpoint format";
        case CRC32C_ERR_UNSUPPORTED:
            return "unsupported operation";
        default:
            return "unknown status";
    }
}

size_t crc32c_stream_context_size(void) {
    return sizeof(crc32c_stream_t);
}

crc32c_status_t crc32c_stream_init(crc32c_stream_t *stream) {
    if (stream == NULL) {
        return CRC32C_ERR_ARGUMENT;
    }
    stream->raw_state = CRC32C_RAW_INITIAL;
    stream->flags = CRC32C_STREAM_FLAG_ACTIVE;
    stream->total_bytes = 0;
    stream->magic = CRC32C_STREAM_MAGIC;
    stream->reserved = 0;
    return CRC32C_OK;
}

crc32c_status_t crc32c_stream_reset(crc32c_stream_t *stream) {
    return crc32c_stream_init(stream);
}

crc32c_status_t crc32c_stream_update(crc32c_stream_t *stream,
                                    const void *data,
                                    size_t length) {
    if (stream == NULL || (data == NULL && length != 0)) {
        return CRC32C_ERR_ARGUMENT;
    }
    if (stream->magic != CRC32C_STREAM_MAGIC ||
        (stream->flags & CRC32C_STREAM_FLAG_ACTIVE) == 0) {
        return CRC32C_ERR_STATE;
    }
    if (length > 0 && stream->total_bytes > UINT64_MAX - (uint64_t)length) {
        return CRC32C_ERR_ARGUMENT;
    }

    stream->raw_state = crc32c_raw_update(stream->raw_state, data, length);
    stream->total_bytes += (uint64_t)length;
    return CRC32C_OK;
}

crc32c_status_t crc32c_stream_final(const crc32c_stream_t *stream,
                                   crc32c_checksum_t *checksum) {
    if (stream == NULL || checksum == NULL) {
        return CRC32C_ERR_ARGUMENT;
    }
    if (stream->magic != CRC32C_STREAM_MAGIC ||
        (stream->flags & CRC32C_STREAM_FLAG_ACTIVE) == 0) {
        return CRC32C_ERR_STATE;
    }
    *checksum = crc32c_raw_final(stream->raw_state);
    return CRC32C_OK;
}

crc32c_status_t crc32c_stream_checkpoint(const crc32c_stream_t *stream,
                                       uint8_t *checkpoint,
                                       size_t checkpoint_size) {
    if (stream == NULL || checkpoint == NULL) {
        return CRC32C_ERR_ARGUMENT;
    }
    if (checkpoint_size != CRC32C_CHECKPOINT_SIZE) {
        return CRC32C_ERR_CHECKPOINT_SIZE;
    }
    if (stream->magic != CRC32C_STREAM_MAGIC ||
        (stream->flags & CRC32C_STREAM_FLAG_ACTIVE) == 0) {
        return CRC32C_ERR_STATE;
    }

    memset(checkpoint, 0, checkpoint_size);
    crc32c_store_le32(checkpoint + 0, CRC32C_CHECKPOINT_MAGIC);
    crc32c_store_le16(checkpoint + 4, 1);
    crc32c_store_le16(checkpoint + 6, CRC32C_CHECKPOINT_SIZE);
    crc32c_store_le32(checkpoint + 8, stream->raw_state);
    crc32c_store_le32(checkpoint + 12, stream->flags);
    crc32c_store_le64(checkpoint + 16, stream->total_bytes);
    crc32c_store_le32(checkpoint + 24, 0);

    uint32_t integrity = crc32c_compute(checkpoint, 28);
    crc32c_store_le32(checkpoint + 28, integrity);
    return CRC32C_OK;
}

crc32c_status_t crc32c_stream_restore(crc32c_stream_t *stream,
                                     const uint8_t *checkpoint,
                                     size_t checkpoint_size) {
    if (stream == NULL || checkpoint == NULL) {
        return CRC32C_ERR_ARGUMENT;
    }
    if (checkpoint_size != CRC32C_CHECKPOINT_SIZE) {
        return CRC32C_ERR_CHECKPOINT_SIZE;
    }
    if (crc32c_load_le32(checkpoint + 0) != CRC32C_CHECKPOINT_MAGIC) {
        return CRC32C_ERR_CHECKPOINT_MAGIC;
    }
    if (crc32c_load_le16(checkpoint + 4) != 1) {
        return CRC32C_ERR_CHECKPOINT_VERSION;
    }
    if (crc32c_load_le16(checkpoint + 6) != CRC32C_CHECKPOINT_SIZE) {
        return CRC32C_ERR_CHECKPOINT_SIZE;
    }
    if (crc32c_load_le32(checkpoint + 12) != CRC32C_STREAM_FLAG_ACTIVE ||
        crc32c_load_le32(checkpoint + 24) != 0) {
        return CRC32C_ERR_CHECKPOINT_FORMAT;
    }

    uint32_t expected = crc32c_compute(checkpoint, 28);
    uint32_t actual = crc32c_load_le32(checkpoint + 28);
    if (expected != actual) {
        return CRC32C_ERR_CHECKPOINT_CHECKSUM;
    }

    stream->raw_state = crc32c_load_le32(checkpoint + 8);
    stream->flags = CRC32C_STREAM_FLAG_ACTIVE;
    stream->total_bytes = crc32c_load_le64(checkpoint + 16);
    stream->magic = CRC32C_STREAM_MAGIC;
    stream->reserved = 0;
    return CRC32C_OK;
}
