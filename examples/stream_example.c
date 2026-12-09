#include "crc32c_stream.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    const char first[] = "hello ";
    const char second[] = "world";
    const char whole[] = "hello world";

    crc32c_stream_t stream;
    crc32c_stream_t recovered;
    uint8_t checkpoint[CRC32C_CHECKPOINT_SIZE];
    uint32_t chunked = 0;
    uint32_t resumed = 0;

    if (crc32c_stream_init(&stream) != CRC32C_OK) {
        return 1;
    }
    if (crc32c_stream_update(&stream, first, strlen(first)) != CRC32C_OK) {
        return 1;
    }
    if (crc32c_stream_checkpoint(&stream, checkpoint, sizeof(checkpoint)) !=
        CRC32C_OK) {
        return 1;
    }
    if (crc32c_stream_update(&stream, second, strlen(second)) != CRC32C_OK) {
        return 1;
    }
    if (crc32c_stream_final(&stream, &chunked) != CRC32C_OK) {
        return 1;
    }

    if (crc32c_stream_restore(&recovered, checkpoint, sizeof(checkpoint)) !=
        CRC32C_OK) {
        return 1;
    }
    if (crc32c_stream_update(&recovered, second, strlen(second)) != CRC32C_OK) {
        return 1;
    }
    if (crc32c_stream_final(&recovered, &resumed) != CRC32C_OK) {
        return 1;
    }

    uint32_t one_shot = crc32c_compute(whole, strlen(whole));
    printf("chunked=%08" PRIx32 " resumed=%08" PRIx32
           " one_shot=%08" PRIx32 " sse42=%d context=%zu\n",
           chunked, resumed, one_shot, crc32c_hardware_supported(),
           crc32c_stream_context_size());

    return chunked == resumed && resumed == one_shot ? 0 : 1;
}
