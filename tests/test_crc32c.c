#include "crc32c_stream.h"

#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "../src/crc32c_table.h"

static int failure_count = 0;
static int check_count = 0;

#define CHECK(condition)                                                       \
    do {                                                                       \
        ++check_count;                                                         \
        if (!(condition)) {                                                    \
            ++failure_count;                                                    \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__,            \
                    #condition);                                               \
        }                                                                      \
    } while (0)

static void check_u32(const char *label, uint32_t actual, uint32_t expected) {
    ++check_count;
    if (actual != expected) {
        ++failure_count;
        fprintf(stderr,
                "FAIL %s:%d: %s: actual=0x%08" PRIx32 " expected=0x%08" PRIx32
                "\n",
                __FILE__, __LINE__, label, actual, expected);
    }
}

static uint32_t reference_table_crc32c(const uint8_t *data, size_t length) {
    uint32_t crc = CRC32C_RAW_INITIAL;
    for (size_t offset = 0; offset < length; ++offset) {
        uint8_t index = (uint8_t)(crc ^ data[offset]);
        crc = (crc >> 8) ^ CRC32C_TABLE[index];
    }
    return crc ^ CRC32C_FINAL_XOR;
}

static uint32_t chunked_crc32c(const uint8_t *data,
                               size_t length,
                               const size_t *chunk_sizes,
                               size_t chunk_count) {
    crc32c_stream_t stream;
    CHECK(crc32c_stream_init(&stream) == CRC32C_OK);

    size_t offset = 0;
    size_t pattern_index = 0;
    while (offset < length) {
        size_t wanted = chunk_sizes[pattern_index % chunk_count];
        ++pattern_index;
        size_t chunk_length = length - offset;
        if (chunk_length > wanted) {
            chunk_length = wanted;
        }
        CHECK(crc32c_stream_update(&stream, data + offset, chunk_length) ==
              CRC32C_OK);
        offset += chunk_length;
    }

    uint32_t checksum = 0;
    CHECK(crc32c_stream_final(&stream, &checksum) == CRC32C_OK);
    return checksum;
}

static void test_known_vectors_and_empty(void) {
    check_u32("standard vector 123456789",
               crc32c_compute((const uint8_t *)"123456789", 9),
               UINT32_C(0xE3069283));
    check_u32("empty NULL", crc32c_compute(NULL, 0), 0);
    check_u32("empty bytes", crc32c_compute((const uint8_t *)"", 0), 0);
    check_u32("raw empty initial/final",
               crc32c_raw_final(crc32c_raw_initial()), 0);
    check_u32("raw 123456789 register",
               crc32c_raw_update(CRC32C_RAW_INITIAL,
                                 (const uint8_t *)"123456789", 9),
               UINT32_C(0x1CF96D7C));

    crc32c_stream_t stream;
    uint32_t checksum = 0;
    CHECK(crc32c_stream_init(&stream) == CRC32C_OK);
    CHECK(crc32c_stream_update(&stream, NULL, 0) == CRC32C_OK);
    CHECK(crc32c_stream_final(&stream, &checksum) == CRC32C_OK);
    check_u32("stream empty", checksum, 0);
}

static void test_matches_independent_table(const uint8_t *payload,
                                           size_t payload_length) {
    for (size_t length = 0; length <= payload_length; ++length) {
        check_u32("compute versus generated table",
                  crc32c_compute(payload, length),
                  reference_table_crc32c(payload, length));
    }
}

static void test_all_two_chunk_splits(const uint8_t *payload) {
    for (size_t length = 0; length <= 256; ++length) {
        uint32_t expected = crc32c_compute(payload, length);
        for (size_t split = 0; split <= length; ++split) {
            crc32c_stream_t stream;
            uint32_t actual = 0;
            CHECK(crc32c_stream_init(&stream) == CRC32C_OK);
            CHECK(crc32c_stream_update(&stream, payload, split) == CRC32C_OK);
            CHECK(crc32c_stream_update(&stream, payload + split,
                                       length - split) == CRC32C_OK);
            CHECK(crc32c_stream_final(&stream, &actual) == CRC32C_OK);
            check_u32("exhaustive split", actual, expected);
        }
    }
}

static void test_boundary_partitions(const uint8_t *payload,
                                     size_t payload_length) {
    static const size_t boundary_lengths[] = {
        0, 1, 2, 3, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65,
        127, 128, 129, 255, 256, 257, 1023, 1024, 1025, 4095, 4096,
        4097, 10000
    };
    static const size_t patterns[][8] = {
        {1},
        {7},
        {8},
        {1, 7},
        {1, 2, 3, 4, 5, 6, 7, 8},
        {15, 16, 17, 31, 32, 33, 63, 64},
        {127, 128, 255, 256, 4096},
        {4096, 1},
        {13, 29, 61, 127, 251, 1009}
    };

    for (size_t length_index = 0;
         length_index < sizeof(boundary_lengths) / sizeof(boundary_lengths[0]);
         ++length_index) {
        size_t length = boundary_lengths[length_index];
        uint32_t expected = crc32c_compute(payload, length);
        for (size_t pattern_index = 0;
             pattern_index < sizeof(patterns) / sizeof(patterns[0]);
             ++pattern_index) {
            uint32_t actual = chunked_crc32c(
                payload, length, patterns[pattern_index],
                sizeof(patterns[pattern_index]) / sizeof(patterns[pattern_index][0]));
            check_u32("boundary partition", actual, expected);
        }
    }

    uint32_t rng = UINT32_C(0x12345678);
    for (size_t trial = 0; trial < 256; ++trial) {
        size_t length = 1 + (size_t)(rng % payload_length);
        uint32_t expected = crc32c_compute(payload, length);
        crc32c_stream_t stream;
        uint32_t actual = 0;
        CHECK(crc32c_stream_init(&stream) == CRC32C_OK);

        size_t offset = 0;
        while (offset < length) {
            rng = rng * UINT32_C(1664525) + UINT32_C(1013904223);
            size_t chunk_length = 1 + (size_t)(rng % 37);
            if (chunk_length > length - offset) {
                chunk_length = length - offset;
            }
            CHECK(crc32c_stream_update(&stream, payload + offset,
                                        chunk_length) == CRC32C_OK);
            offset += chunk_length;
        }
        CHECK(crc32c_stream_final(&stream, &actual) == CRC32C_OK);
        check_u32("deterministic random partition", actual, expected);
    }
}

static void test_checkpoint_roundtrip(const uint8_t *payload,
                                      size_t payload_length) {
    static const size_t cuts[] = {
        0, 1, 2, 7, 8, 9, 31, 32, 33, 63, 64, 65, 127, 128, 255, 256,
        4095, 4096, 4097, 8191, 8192, 8193, 9999, 10000
    };

    for (size_t cut_index = 0; cut_index < sizeof(cuts) / sizeof(cuts[0]);
         ++cut_index) {
        size_t cut = cuts[cut_index];
        if (cut > payload_length) {
            continue;
        }
        uint32_t expected = crc32c_compute(payload, payload_length);

        crc32c_stream_t first;
        crc32c_stream_t restored;
        uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
        uint8_t second_checkpoint[CRC32C_CHECKPOINT_SIZE];
        uint32_t actual = 0;

        CHECK(crc32c_stream_init(&first) == CRC32C_OK);
        CHECK(crc32c_stream_update(&first, payload, cut) == CRC32C_OK);
        CHECK(crc32c_stream_checkpoint(&first, checkpoint, sizeof(checkpoint)) ==
              CRC32C_OK);
        CHECK(crc32c_stream_checkpoint(&first, second_checkpoint,
                                        sizeof(second_checkpoint)) == CRC32C_OK);
        CHECK(memcmp(checkpoint, second_checkpoint, sizeof(checkpoint)) == 0);

        CHECK(crc32c_stream_restore(&restored, checkpoint, sizeof(checkpoint)) ==
              CRC32C_OK);
        CHECK(restored.total_bytes == cut);
        CHECK(crc32c_stream_update(&restored, payload + cut,
                                   payload_length - cut) == CRC32C_OK);
        CHECK(crc32c_stream_final(&restored, &actual) == CRC32C_OK);
        check_u32("checkpoint resume", actual, expected);
    }

    crc32c_stream_t empty_stream;
    crc32c_stream_t empty_restored;
    uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
    uint32_t checksum = 1;
    CHECK(crc32c_stream_init(&empty_stream) == CRC32C_OK);
    CHECK(crc32c_stream_checkpoint(&empty_stream, checkpoint,
                                   sizeof(checkpoint)) == CRC32C_OK);
    CHECK(crc32c_stream_restore(&empty_restored, checkpoint,
                                sizeof(checkpoint)) == CRC32C_OK);
    CHECK(empty_restored.total_bytes == 0);
    CHECK(crc32c_stream_final(&empty_restored, &checksum) == CRC32C_OK);
    check_u32("empty checkpoint", checksum, 0);
}

static void test_checkpoint_corruption_and_sizes(void) {
    crc32c_stream_t stream;
    uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
    CHECK(crc32c_stream_init(&stream) == CRC32C_OK);
    CHECK(crc32c_stream_update(&stream, (const uint8_t *)"checkpoint-payload",
                               18) == CRC32C_OK);
    CHECK(crc32c_stream_checkpoint(&stream, checkpoint, sizeof(checkpoint)) ==
          CRC32C_OK);

    for (size_t offset = 0; offset < CRC32C_CHECKPOINT_SIZE; ++offset) {
        uint8_t corrupted[CRC32C_CHECKPOINT_SIZE];
        crc32c_stream_t restored;
        memcpy(corrupted, checkpoint, sizeof(corrupted));
        corrupted[offset] ^= (uint8_t)(1U << (offset % 8U));
        crc32c_status_t status =
            crc32c_stream_restore(&restored, corrupted, sizeof(corrupted));
        CHECK(status != CRC32C_OK);
        CHECK(status >= CRC32C_ERR_ARGUMENT && status <= CRC32C_ERR_UNSUPPORTED);
    }

    CHECK(crc32c_stream_checkpoint(&stream, checkpoint, 31) ==
          CRC32C_ERR_CHECKPOINT_SIZE);
    CHECK(crc32c_stream_restore(&stream, checkpoint, 31) ==
          CRC32C_ERR_CHECKPOINT_SIZE);
    CHECK(crc32c_stream_checkpoint(NULL, checkpoint, sizeof(checkpoint)) ==
          CRC32C_ERR_ARGUMENT);
    CHECK(crc32c_stream_restore(NULL, checkpoint, sizeof(checkpoint)) ==
          CRC32C_ERR_ARGUMENT);

    uint8_t zero_checkpoint[CRC32C_CHECKPOINT_SIZE] = {0};
    crc32c_stream_t restored;
    CHECK(crc32c_stream_restore(&restored, zero_checkpoint,
                                sizeof(zero_checkpoint)) ==
          CRC32C_ERR_CHECKPOINT_MAGIC);

    uint8_t bad_version[CRC32C_CHECKPOINT_SIZE];
    memcpy(bad_version, checkpoint, sizeof(bad_version));
    bad_version[4] = 2;
    bad_version[5] = 0;
    CHECK(crc32c_stream_restore(&restored, bad_version, sizeof(bad_version)) ==
          CRC32C_ERR_CHECKPOINT_VERSION);

    uint8_t bad_header_size[CRC32C_CHECKPOINT_SIZE];
    memcpy(bad_header_size, checkpoint, sizeof(bad_header_size));
    bad_header_size[6] = 31;
    bad_header_size[7] = 0;
    CHECK(crc32c_stream_restore(&restored, bad_header_size,
                                sizeof(bad_header_size)) ==
          CRC32C_ERR_CHECKPOINT_SIZE);

    uint8_t bad_checksum[CRC32C_CHECKPOINT_SIZE];
    memcpy(bad_checksum, checkpoint, sizeof(bad_checksum));
    bad_checksum[28] ^= 0x01U;
    CHECK(crc32c_stream_restore(&restored, bad_checksum,
                                sizeof(bad_checksum)) ==
          CRC32C_ERR_CHECKPOINT_CHECKSUM);

    uint8_t bad_reserved[CRC32C_CHECKPOINT_SIZE];
    memcpy(bad_reserved, checkpoint, sizeof(bad_reserved));
    bad_reserved[24] = 1;
    CHECK(crc32c_stream_restore(&restored, bad_reserved,
                                sizeof(bad_reserved)) ==
          CRC32C_ERR_CHECKPOINT_FORMAT);
}

static void test_data_corruption_offsets(const uint8_t *payload) {
    const size_t length = 256;
    uint8_t corrupted[length];
    uint32_t original = crc32c_compute(payload, length);

    for (size_t offset = 0; offset < length; ++offset) {
        memcpy(corrupted, payload, length);
        corrupted[offset] ^= 0x01U;
        uint32_t detected = crc32c_compute(corrupted, length);
        CHECK(detected != original);
    }
}

static void test_argument_and_convention_contracts(void) {
    crc32c_stream_t stream;
    uint32_t checksum = 0;

    CHECK(crc32c_stream_init(NULL) == CRC32C_ERR_ARGUMENT);
    CHECK(crc32c_stream_update(NULL, (const uint8_t *)"x", 1) ==
          CRC32C_ERR_ARGUMENT);
    CHECK(crc32c_stream_init(&stream) == CRC32C_OK);
    CHECK(crc32c_stream_update(&stream, NULL, 1) == CRC32C_ERR_ARGUMENT);
    CHECK(crc32c_stream_final(NULL, &checksum) == CRC32C_ERR_ARGUMENT);
    CHECK(crc32c_stream_final(&stream, NULL) == CRC32C_ERR_ARGUMENT);
    CHECK(crc32c_stream_reset(&stream) == CRC32C_OK);

    for (int status = CRC32C_OK; status <= CRC32C_ERR_UNSUPPORTED; ++status) {
        CHECK(crc32c_status_string((crc32c_status_t)status) != NULL);
    }
    CHECK(crc32c_stream_context_size() <= 64U);

    uint32_t abc = crc32c_compute((const uint8_t *)"abc", 3);
    uint32_t abcdef = crc32c_compute((const uint8_t *)"abcdef", 6);
    uint32_t mixed_as_raw =
        crc32c_raw_final(crc32c_raw_update(abc, (const uint8_t *)"def", 3));
    CHECK(mixed_as_raw != abcdef);

    uint32_t correct_resume_from_checksum = crc32c_raw_final(
        crc32c_raw_update(abc ^ CRC32C_FINAL_XOR, (const uint8_t *)"def", 3));
    check_u32("checksum converted back to raw state",
              correct_resume_from_checksum, abcdef);

    uint64_t long_offset = UINT64_C(5) * 1024U * 1024U * 1024U + 1U;
    uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
    uint8_t long_checkpoint[CRC32C_CHECKPOINT_SIZE];
    crc32c_stream_t long_restored;
    CHECK(crc32c_stream_init(&stream) == CRC32C_OK);
    CHECK(crc32c_stream_checkpoint(&stream, checkpoint, sizeof(checkpoint)) ==
          CRC32C_OK);
    memcpy(long_checkpoint, checkpoint, sizeof(long_checkpoint));
    for (size_t index = 0; index < 8; ++index) {
        long_checkpoint[16 + index] =
            (uint8_t)((long_offset >> (8 * index)) & 0xFFU);
    }
    uint32_t integrity = crc32c_compute(long_checkpoint, 28);
    for (size_t index = 0; index < 4; ++index) {
        long_checkpoint[28 + index] =
            (uint8_t)((integrity >> (8 * index)) & 0xFFU);
    }
    CHECK(crc32c_stream_restore(&long_restored, long_checkpoint,
                                sizeof(long_checkpoint)) == CRC32C_OK);
    CHECK(long_restored.total_bytes == long_offset);
}

int main(void) {
    static uint8_t payload[10000];
    uint64_t generator = UINT64_C(0x243F6A8885A308D3);
    for (size_t offset = 0; offset < sizeof(payload); ++offset) {
        generator ^= generator << 13;
        generator ^= generator >> 7;
        generator ^= generator << 17;
        payload[offset] = (uint8_t)(generator >> ((offset & 7U) * 8U));
    }

    printf("crc32c test: SSE4.2=%s, context=%zu bytes\n",
           crc32c_hardware_supported() ? "yes" : "no",
           crc32c_stream_context_size());

    test_known_vectors_and_empty();
    test_matches_independent_table(payload, 1024);
    test_all_two_chunk_splits(payload);
    test_boundary_partitions(payload, sizeof(payload));
    test_checkpoint_roundtrip(payload, sizeof(payload));
    test_checkpoint_corruption_and_sizes();
    test_data_corruption_offsets(payload);
    test_argument_and_convention_contracts();

    printf("crc32c test: %d checks, %d failures\n", check_count, failure_count);
    return failure_count == 0 ? 0 : 1;
}
