/*
 * paged_index_c.h — stable C ABI for the ordered paged KV index.
 *
 * All functions are thread-safe: the C++ implementation serializes mutations
 * and gives scans a coherent shared-lock snapshot. Entries handed to the
 * scan callback are valid only for the duration of that callback.
 */
#ifndef PAGED_INDEX_C_H
#define PAGED_INDEX_C_H

#include <stddef.h>
#include <stdint.h>

#if defined(__cplusplus)
extern "C" {
#endif

#define PI_OK 0
#define PI_FOUND 1
#define PI_MISSING 0
#define PI_ERROR (-1)

typedef struct pi_index pi_index;

typedef struct pi_entry {
    uint64_t key;
    uint64_t value;
} pi_entry;

/* Callback returning 0 continues the scan; returning non-zero stops it. */
typedef int (*pi_scan_callback)(void* user_data, const pi_entry* entry);

/* Create an index with the given page capacity (must be >= 2). NULL on bad
 * arguments or allocation failure. */
pi_index* pi_create(uint32_t page_capacity);

void pi_destroy(pi_index* index);

/* Insert or update. Returns 1 when a new key was inserted, 0 when an
 * existing key was updated, -1 on error. */
int pi_put(pi_index* index, uint64_t key, uint64_t value);

/* Point lookup. Returns 1 if found (value written to *out when non-NULL),
 * 0 if missing, -1 on error. */
int pi_get(const pi_index* index, uint64_t key, uint64_t* out_value);

/* Remove a key. Returns 1 if removed, 0 if absent, -1 on error. */
int pi_erase(pi_index* index, uint64_t key);

uint64_t pi_size(const pi_index* index);

/* Inclusive ordered range scan [lo, hi]. Returns number of entries visited
 * (or -1 on error). The callback is invoked in ascending key order. */
uint64_t pi_scan_range(const pi_index* index, uint64_t lo, uint64_t hi,
                       pi_scan_callback callback, void* user_data);

/* Validate invariants; writes a NUL-terminated diagnosis into buf (at most
 * buf_size bytes). Returns 1 if valid, 0 if a violation was found, -1 on
 * error. */
int pi_verify(const pi_index* index, char* buf, size_t buf_size);

const char* pi_version(void);

#if defined(__cplusplus)
}
#endif

#endif /* PAGED_INDEX_C_H */
