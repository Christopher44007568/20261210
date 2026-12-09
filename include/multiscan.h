/*
 * multiscan — compact high-throughput multi-pattern byte scanner.
 *
 * Public C ABI (C11, zero third-party dependencies). The engine is byte
 * oriented: every position is a byte offset into the original buffer and
 * matching never decodes, re-encodes or truncates the input.
 *
 * Canonical result order (identical to the independent per-pattern reference
 * scan shipped in python/multiscan/reference.py):
 *   1. start offset ascending
 *   2. match length descending            (longest first at the same start)
 *   3. pattern id ascending               (stable tie-break)
 *
 * Every overlapping occurrence of every registered pattern is reported,
 * including duplicate pattern texts registered under different ids.
 */
#ifndef MULTISCAN_H
#define MULTISCAN_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MS_VERSION_MAJOR 1
#define MS_VERSION_MINOR 0
#define MS_VERSION_PATCH 0

/* Case rule for one pattern. MS_CASE_ASCII_INSENSITIVE folds only the ASCII
 * letters A-Z <-> a-z at the byte level (the same rule as Python's
 * bytes.lower() / grep -i under LC_ALL=C). All other bytes, including UTF-8
 * lead/continuation bytes and NUL, compare exactly. */
typedef enum ms_case_mode {
    MS_CASE_SENSITIVE = 0,
    MS_CASE_ASCII_INSENSITIVE = 1
} ms_case_mode;

typedef struct ms_pattern {
    const uint8_t *data; /* pattern bytes; copied by ms_create/ms_replace */
    size_t len;          /* pattern length in bytes (0 allowed) */
    int case_mode;       /* ms_case_mode value */
} ms_pattern;

typedef struct ms_hit {
    uint32_t pid;   /* pattern id = registration index, 0-based */
    uint32_t start; /* inclusive byte offset of the first matched byte */
    uint32_t end;   /* exclusive byte offset (start + pattern length) */
} ms_hit;

/* Dynamic hit array. ms_scan appends and grows as needed. The caller owns
 * the storage and must call ms_hit_vec_free() when done. */
typedef struct ms_hit_vec {
    ms_hit *items;
    size_t n;
    size_t cap;
} ms_hit_vec;

typedef struct ms_scanner ms_scanner;

/* Build a scanner from a pattern set. Pattern bytes are copied, so the
 * caller's buffers may be released immediately after the call. Returns NULL
 * on invalid arguments or allocation failure; ms_last_error() describes why.
 * A pattern set with n == 0 is valid and produces no hits. */
ms_scanner *ms_create(const ms_pattern *patterns, size_t n);

/* Destroy a scanner (safe with NULL). */
void ms_destroy(ms_scanner *scanner);

/* Atomically replace the whole pattern set of an existing scanner. The
 * scanner pointer stays valid; scans running concurrently against the old
 * index finish against the old engine before it is freed (read/write lock).
 * On failure the previous pattern set remains active and -1 is returned. */
int ms_replace(ms_scanner *scanner, const ms_pattern *patterns, size_t n);

/* Scan input[0..len). Hits are appended to *out in canonical order; the
 * vector is sorted in place before returning. Returns 0 on success, -1 on
 * error (allocation failure). The call is thread-safe for concurrent scans
 * on the same scanner. */
int ms_scan(ms_scanner *scanner, const uint8_t *input, size_t len,
            ms_hit_vec *out);

/* Convenience wrapper: returns a malloc'd hit array (*out_hits may be NULL
 * when *out_n == 0). Free with ms_free_hits(). */
int ms_scan_alloc(ms_scanner *scanner, const uint8_t *input, size_t len,
                  ms_hit **out_hits, size_t *out_n);

void ms_free_hits(ms_hit *hits);

void ms_hit_vec_init(ms_hit_vec *out);
void ms_hit_vec_free(ms_hit_vec *out);

/* Sort an arbitrary hit array with the canonical comparator. */
void ms_sort_hits(ms_hit *hits, size_t n);

/* Total bytes of all registered pattern texts (the memory budget base). */
size_t ms_pattern_text_bytes(ms_scanner *scanner);

/* Bytes of auxiliary index structures owned by the scanner (signature hash
 * tables, direct tables, offset/chain arrays, per-mode empty lists). The
 * pattern text blob itself is the budget base and is not counted here. */
size_t ms_index_bytes(ms_scanner *scanner);

/* Monotonic generation: 1 after ms_create, incremented after every successful
 * ms_replace. Useful to prove scans never mix pattern-set versions. */
uint64_t ms_generation(ms_scanner *scanner);

const char *ms_version_string(void);
const char *ms_last_error(void);

#ifdef __cplusplus
}
#endif

#endif /* MULTISCAN_H */
