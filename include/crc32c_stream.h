#ifndef CRC32C_STREAM_H
#define CRC32C_STREAM_H

#include <stddef.h>
#include <stdint.h>

#if defined(__cplusplus)
extern "C" {
#endif

#define CRC32C_LIBRARY_VERSION "1.0.0"
#define CRC32C_VERSION_MAJOR 1
#define CRC32C_VERSION_MINOR 0
#define CRC32C_VERSION_PATCH 0

/* Canonical CRC-32C (Castagnoli) convention. */
#define CRC32C_POLYNOMIAL_REFLECTED UINT32_C(0x82F63B78)
#define CRC32C_RAW_INITIAL UINT32_C(0xFFFFFFFF)
#define CRC32C_FINAL_XOR UINT32_C(0xFFFFFFFF)

/* Stable on-disk/cross-process checkpoint size in bytes. */
#define CRC32C_CHECKPOINT_SIZE 32U
#define CRC32C_RECOMMENDED_CHUNK_SIZE 16384U

typedef uint32_t crc32c_checksum_t;

typedef enum {
    CRC32C_OK = 0,
    CRC32C_ERR_ARGUMENT = 1,
    CRC32C_ERR_STATE = 2,
    CRC32C_ERR_CHECKPOINT_SIZE = 3,
    CRC32C_ERR_CHECKPOINT_MAGIC = 4,
    CRC32C_ERR_CHECKPOINT_VERSION = 5,
    CRC32C_ERR_CHECKPOINT_CHECKSUM = 6,
    CRC32C_ERR_CHECKPOINT_FORMAT = 7,
    CRC32C_ERR_UNSUPPORTED = 8
} crc32c_status_t;

#define CRC32C_STREAM_MAGIC UINT32_C(0x43524333) /* little-endian bytes: 3 C R C */
#define CRC32C_STREAM_FLAG_ACTIVE UINT32_C(0x00000001)
#define CRC32C_CHECKPOINT_MAGIC UINT32_C(0x43323343) /* little-endian bytes: C 3 2 C */

/*
 * O(1) streaming state.  The library never allocates or caches the whole
 * payload.  raw_state is the un-finalized reflected CRC register; it is the
 * value that must be carried across chunk boundaries and processes.
 */
typedef struct crc32c_stream {
    uint32_t raw_state;
    uint32_t flags;
    uint64_t total_bytes;
    uint32_t magic;
    uint32_t reserved;
} crc32c_stream_t;

/* One-shot canonical CRC-32C.  data may be NULL only when length is zero. */
crc32c_checksum_t crc32c_compute(const void *data, size_t length);

/*
 * Low-level raw register operations.  These deliberately do not apply the
 * initial value or final XOR.  Prefer crc32c_stream_* for chunked work so the
 * canonical convention and checkpoint format are always used.
 */
uint32_t crc32c_raw_initial(void);
uint32_t crc32c_raw_update(uint32_t raw_state, const void *data, size_t length);
uint32_t crc32c_raw_final(uint32_t raw_state);

/* Returns nonzero when the runtime SSE4.2 implementation is available. */
int crc32c_hardware_supported(void);

const char *crc32c_status_string(crc32c_status_t status);
size_t crc32c_stream_context_size(void);

crc32c_status_t crc32c_stream_init(crc32c_stream_t *stream);
crc32c_status_t crc32c_stream_reset(crc32c_stream_t *stream);
crc32c_status_t crc32c_stream_update(crc32c_stream_t *stream,
                                    const void *data,
                                    size_t length);
crc32c_status_t crc32c_stream_final(const crc32c_stream_t *stream,
                                    crc32c_checksum_t *checksum);

/*
 * Serialize/restore a mid-stream raw state.  checkpoint_size must be
 * CRC32C_CHECKPOINT_SIZE.  The checkpoint includes a CRC-32C integrity field
 * and uses explicit little-endian fields, so it is portable across processes
 * and machines with the same format version.
 */
crc32c_status_t crc32c_stream_checkpoint(const crc32c_stream_t *stream,
                                         uint8_t *checkpoint,
                                         size_t checkpoint_size);
crc32c_status_t crc32c_stream_restore(crc32c_stream_t *stream,
                                      const uint8_t *checkpoint,
                                      size_t checkpoint_size);

#if defined(__cplusplus)
}
#endif

#endif /* CRC32C_STREAM_H */
