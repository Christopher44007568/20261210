/*
 * multiscan core: compact signature-filter multi-pattern scanner.
 *
 * Design summary
 * --------------
 * Each pattern is classified by length and indexed by a fixed-width
 * signature of its first bytes:
 *   length 1 -> direct 256-entry table
 *   length 2 -> direct 65536-entry table (256 KiB)
 *   length 3 -> compact open-address hash on a 24-bit signature
 *   length >=4 -> compact open-address hash on a 32-bit signature
 * Empty patterns are recorded separately and match at every position.
 *
 * At every input position the corresponding signature is looked up; a hash
 * hit only means "anchor matches", so every candidate is verified against
 * the full pattern bytes before a hit is emitted. The position cursor moves
 * by exactly one byte and the loop has an explicit scalar tail, so overlapping
 * matches, matches crossing any block boundary and matches ending on the
 * final byte are all covered. No input length is capped.
 *
 * Sensitive and ASCII-insensitive patterns live in two independent sub-indexes
 * and are scanned with raw / folded keys respectively. Pattern bytes are
 * stored once in a contiguous blob; all index metadata is O(n_patterns).
 */
#include "multiscan.h"

#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct ms_sub {
    uint32_t npat;        /* patterns of this case mode (including empty) */
    uint32_t *tab1;       /* 256 heads, NULL when unused */
    uint32_t *tab2;       /* 65536 heads, NULL when unused */
    uint32_t *head3;      /* direct-home chain heads for length-3 anchors */
    uint32_t cap3;
    uint32_t *head4;      /* direct-home chain heads for length>=4 anchors */
    uint32_t cap4;
    uint8_t *bloom;       /* k=1 presence gate over h3/h4 anchor keys */
    uint32_t bloom_mask;  /* bloom_bits - 1 (bloom_bits is power of two) */
    uint32_t *empty;      /* ids of zero-length patterns */
    uint32_t nempty;
} ms_sub;

typedef struct ms_engine {
    uint32_t n;
    uint8_t *blob;        /* concatenated pattern texts (the budget base) */
    uint32_t *off;        /* n+1 offsets; pattern pid k is blob[off[k]..off[k+1]) */
    uint32_t *nxt;        /* collision-chain link per pattern id */
    uint32_t *anchor;     /* signature key per pattern id (h3/h4 chains) */
    uint8_t fold[256];    /* ASCII case fold table */
    ms_sub sub[2];        /* [MS_CASE_SENSITIVE], [MS_CASE_ASCII_INSENSITIVE] */
    size_t pattern_bytes;
    size_t index_bytes;   /* auxiliary index allocations only */
} ms_engine;

#define MS_NO_PID UINT32_MAX

struct ms_scanner {
    pthread_rwlock_t lock;
    ms_engine *eng;
    uint64_t generation;
};

static _Thread_local char g_err[256];

static void seterr(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_err, sizeof(g_err), fmt, ap);
    va_end(ap);
}

const char *ms_last_error(void) { return g_err; }
const char *ms_version_string(void) { return "1.0.0"; }

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

static void *index_alloc(ms_engine *e, size_t bytes) {
    void *p = malloc(bytes ? bytes : 1);
    if (!p) return NULL;
    e->index_bytes += bytes;
    return p;
}

static uint32_t next_pow2(uint32_t x) {
    uint32_t c = 1;
    while (c < x) c <<= 1;
    return c;
}

static inline uint32_t hash32(uint32_t x) {
    x ^= x >> 16;
    x *= 0x7eb352dU;
    x ^= x >> 15;
    x *= 0x846ca68bU;
    x ^= x >> 16;
    return x;
}

/* k=1 Bloom gate: a set bit means "some anchor hashes here". It never has
 * false negatives, so clearing the bit proves no anchor match; a set bit
 * only delegates to the exact chain index. */
static inline int bloom_test(const uint8_t *bloom, uint32_t mask,
                             uint32_t hash_value) {
    uint32_t bit = hash_value & mask;
    return (bloom[bit >> 3] & (uint8_t)(1u << (bit & 7))) != 0;
}

static inline uint16_t load_u16le(const uint8_t *p) {
    uint16_t v;
    memcpy(&v, p, sizeof(v));
    return v;
}

static inline uint32_t load_u32le(const uint8_t *p) {
    uint32_t v;
    memcpy(&v, p, sizeof(v));
    return v;
}

static inline uint32_t signature_raw(const uint8_t *p, unsigned k) {
    uint32_t sig = 0;
    for (unsigned j = 0; j < k; ++j) sig |= (uint32_t)p[j] << (8 * j);
    return sig;
}

static inline uint32_t signature_folded(const uint8_t *p, unsigned k,
                                        const uint8_t *fold) {
    uint32_t sig = 0;
    for (unsigned j = 0; j < k; ++j)
        sig |= (uint32_t)fold[p[j]] << (8 * j);
    return sig;
}

/* ------------------------------------------------------------------ */
/* Engine construction                                                 */
/* ------------------------------------------------------------------ */

static void engine_destroy(ms_engine *e) {
    if (!e) return;
    free(e->blob);
    free(e->off);
    free(e->nxt);
    free(e->anchor);
    for (int m = 0; m < 2; ++m) {
        free(e->sub[m].tab1);
        free(e->sub[m].tab2);
        free(e->sub[m].head3);
        free(e->sub[m].head4);
        free(e->sub[m].bloom);
        free(e->sub[m].empty);
    }
    free(e);
}

static ms_engine *engine_build(const ms_pattern *patterns, size_t n) {
    if (n > UINT32_MAX) {
        seterr("too many patterns (maximum %u)", UINT32_MAX);
        return NULL;
    }
    for (size_t i = 0; i < n; ++i) {
        if (!patterns[i].data && patterns[i].len != 0) {
            seterr("pattern %zu has null data", i);
            return NULL;
        }
        if (patterns[i].case_mode != MS_CASE_SENSITIVE &&
            patterns[i].case_mode != MS_CASE_ASCII_INSENSITIVE) {
            seterr("pattern %zu has invalid case_mode %d", i,
                   patterns[i].case_mode);
            return NULL;
        }
    }

    size_t total = 0;
    for (size_t i = 0; i < n; ++i) total += patterns[i].len;
    if (total > UINT32_MAX) {
        seterr("pattern text total exceeds 4 GiB; 32-bit offsets are used");
        return NULL;
    }

    ms_engine *e = calloc(1, sizeof(*e));
    if (!e) {
        seterr("out of memory building scanner");
        return NULL;
    }
    e->n = (uint32_t)n;
    e->pattern_bytes = total;
    for (int b = 0; b < 256; ++b)
        e->fold[b] = (uint8_t)((b >= 'A' && b <= 'Z') ? b + 32 : b);

    e->blob = malloc(total ? total : 1);
    e->off = index_alloc(e, (n + 1) * sizeof(uint32_t));
    e->nxt = index_alloc(e, n * sizeof(uint32_t));
    e->anchor = index_alloc(e, n * sizeof(uint32_t));
    if (!e->blob || !e->off || !e->nxt || !e->anchor) {
        seterr("out of memory allocating pattern storage");
        engine_destroy(e);
        return NULL;
    }
    memset(e->nxt, 0xff, n * sizeof(uint32_t));
    memset(e->anchor, 0xff, n * sizeof(uint32_t));

    size_t pos = 0;
    for (size_t i = 0; i < n; ++i) {
        e->off[i] = (uint32_t)pos;
        if (patterns[i].len)
            memcpy(e->blob + pos, patterns[i].data, patterns[i].len);
        pos += patterns[i].len;
    }
    e->off[n] = (uint32_t)pos;

    /* Count patterns per case mode and length class. Class indices:
     * 0 -> length 1, 1 -> length 2, 2 -> length 3, 3 -> length >= 4. */
    uint32_t cnt[2][4] = {{0, 0, 0, 0}, {0, 0, 0, 0}};
    uint32_t empty_cnt[2] = {0, 0};
    for (size_t i = 0; i < n; ++i) {
        int m = patterns[i].case_mode;
        uint32_t len = (uint32_t)patterns[i].len;
        e->sub[m].npat++;
        if (len == 0) empty_cnt[m]++;
        else if (len == 1) cnt[m][0]++;
        else if (len == 2) cnt[m][1]++;
        else if (len == 3) cnt[m][2]++;
        else cnt[m][3]++;
    }

    for (int m = 0; m < 2; ++m) {
        ms_sub *sb = &e->sub[m];
        if (cnt[m][0]) {
            sb->tab1 = index_alloc(e, 256 * sizeof(uint32_t));
            if (!sb->tab1) goto oom;
            memset(sb->tab1, 0xff, 256 * sizeof(uint32_t));
        }
        if (cnt[m][1]) {
            sb->tab2 = index_alloc(e, 65536 * sizeof(uint32_t));
            if (!sb->tab2) goto oom;
            memset(sb->tab2, 0xff, 65536 * sizeof(uint32_t));
        }
        if (cnt[m][2]) {
            sb->cap3 = next_pow2(cnt[m][2] < 8 ? 8 : cnt[m][2]);
            sb->head3 = index_alloc(e, sb->cap3 * sizeof(uint32_t));
            if (!sb->head3) goto oom;
            memset(sb->head3, 0xff, sb->cap3 * sizeof(uint32_t));
        }
        if (cnt[m][3]) {
            sb->cap4 = next_pow2(cnt[m][3] < 8 ? 8 : cnt[m][3]);
            sb->head4 = index_alloc(e, sb->cap4 * sizeof(uint32_t));
            if (!sb->head4) goto oom;
            memset(sb->head4, 0xff, sb->cap4 * sizeof(uint32_t));
        }
        uint32_t anchor_count = cnt[m][2] + cnt[m][3];
        if (anchor_count) {
            /* k=1 Bloom gate: ~8 bits per anchor, at least 64 Ki bits so
             * the table stays cache-friendly for small sets. */
            uint32_t bits = next_pow2(anchor_count * 8U < 65536U
                                          ? 65536U
                                          : anchor_count * 8U);
            sb->bloom_mask = bits - 1;
            sb->bloom = index_alloc(e, bits / 8);
            if (!sb->bloom) goto oom;
            memset(sb->bloom, 0, bits / 8);
        }
        if (empty_cnt[m]) {
            sb->empty = index_alloc(e, empty_cnt[m] * sizeof(uint32_t));
            if (!sb->empty) goto oom;
            sb->nempty = empty_cnt[m];
        }
    }

    uint32_t empty_cursor[2] = {0, 0};
    for (uint32_t pid = 0; pid < e->n; ++pid) {
        const ms_pattern *p = &patterns[pid];
        int m = p->case_mode;
        uint32_t len = (uint32_t)p->len;
        const uint8_t *bytes = e->blob + e->off[pid];
        ms_sub *sb = &e->sub[m];

        if (len == 0) {
            sb->empty[empty_cursor[m]++] = pid;
            continue;
        }
        if (len == 1) {
            uint32_t key = m == MS_CASE_ASCII_INSENSITIVE ? e->fold[bytes[0]]
                                                            : bytes[0];
            e->nxt[pid] = sb->tab1[key];
            sb->tab1[key] = pid;
        } else if (len == 2) {
            uint32_t key = m == MS_CASE_ASCII_INSENSITIVE
                               ? signature_folded(bytes, 2, e->fold)
                               : signature_raw(bytes, 2);
            e->nxt[pid] = sb->tab2[key];
            sb->tab2[key] = pid;
        } else if (len == 3) {
            uint32_t key = m == MS_CASE_ASCII_INSENSITIVE
                               ? signature_folded(bytes, 3, e->fold)
                               : signature_raw(bytes, 3);
            e->anchor[pid] = key;
            uint32_t idx = hash32(key) & (sb->cap3 - 1);
            e->nxt[pid] = sb->head3[idx];
            sb->head3[idx] = pid;
            uint32_t bit = hash32(key) & sb->bloom_mask;
            sb->bloom[bit >> 3] |= (uint8_t)(1u << (bit & 7));
        } else {
            uint32_t key = m == MS_CASE_ASCII_INSENSITIVE
                               ? signature_folded(bytes, 4, e->fold)
                               : load_u32le(bytes);
            e->anchor[pid] = key;
            uint32_t idx = hash32(key) & (sb->cap4 - 1);
            e->nxt[pid] = sb->head4[idx];
            sb->head4[idx] = pid;
            uint32_t bit = hash32(key) & sb->bloom_mask;
            sb->bloom[bit >> 3] |= (uint8_t)(1u << (bit & 7));
        }
    }
    return e;

oom:
    seterr("out of memory building scanner index");
    engine_destroy(e);
    return NULL;
}

/* ------------------------------------------------------------------ */
/* Hit collection and canonical ordering                               */
/* ------------------------------------------------------------------ */

void ms_hit_vec_init(ms_hit_vec *out) {
    out->items = NULL;
    out->n = 0;
    out->cap = 0;
}

void ms_hit_vec_free(ms_hit_vec *out) {
    if (!out) return;
    free(out->items);
    out->items = NULL;
    out->n = 0;
    out->cap = 0;
}

static inline int hit_push(ms_hit_vec *out, uint32_t pid, uint32_t start,
                           uint32_t end) {
    if (out->n == out->cap) {
        size_t new_cap = out->cap ? out->cap * 2 : 256;
        ms_hit *grown = realloc(out->items, new_cap * sizeof(ms_hit));
        if (!grown) return -1;
        out->items = grown;
        out->cap = new_cap;
    }
    out->items[out->n++] = (ms_hit){pid, start, end};
    return 0;
}

static int compare_hits(const void *a, const void *b) {
    const ms_hit *x = (const ms_hit *)a;
    const ms_hit *y = (const ms_hit *)b;
    if (x->start != y->start) return x->start < y->start ? -1 : 1;
    uint32_t lx = x->end - x->start;
    uint32_t ly = y->end - y->start;
    if (lx != ly) return lx > ly ? -1 : 1; /* longest first */
    if (x->pid != y->pid) return x->pid < y->pid ? -1 : 1;
    return 0;
}

void ms_sort_hits(ms_hit *hits, size_t n) {
    if (n > 1) qsort(hits, n, sizeof(ms_hit), compare_hits);
}

/* ------------------------------------------------------------------ */
/* Scan kernels                                                        */
/* ------------------------------------------------------------------ */

static inline int emit_chain_exact(const uint32_t *link, uint32_t head,
                                   uint32_t start, uint32_t end,
                                   ms_hit_vec *out) {
    while (head != MS_NO_PID) {
        if (hit_push(out, head, start, end)) return -1;
        head = link[head];
    }
    return 0;
}

/* Full-pattern verification for a length>=4 anchor candidate. Returns 0 on
 * success (matched or not), -1 if result storage ran out. */
static inline int verify_candidate(const ms_engine *e, uint32_t pid,
                                   const uint8_t *input, size_t pos, size_t len,
                                   int insensitive, ms_hit_vec *out) {
    uint32_t begin = e->off[pid];
    uint32_t plen = e->off[pid + 1] - begin;
    if (pos + plen > len) return 0;
    const uint8_t *pat = e->blob + begin;
    const uint8_t *hay = input + pos;
    if (insensitive) {
        for (uint32_t k = 0; k < plen; ++k) {
            if (e->fold[hay[k]] != e->fold[pat[k]]) return 0;
        }
    } else if (plen != 0 && memcmp(hay, pat, plen) != 0) {
        return 0;
    }
    return hit_push(out, pid, (uint32_t)pos, (uint32_t)(pos + plen));
}

static int scan_sub(const ms_engine *e, const ms_sub *sb, int mode,
                    const uint8_t *input, size_t len, ms_hit_vec *out) {
    const uint8_t *fold = e->fold;
    size_t i = 0;

    /* Main region: at least four bytes remain, so every signature class is
     * safe to read without per-class length guards. */
    for (; i + 4 <= len; ++i) {
        if (sb->tab1) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE ? fold[input[i]]
                                                             : input[i];
            uint32_t head = sb->tab1[key];
            if (head != MS_NO_PID &&
                emit_chain_exact(e->nxt, head, (uint32_t)i, (uint32_t)(i + 1),
                                 out))
                return -1;
        }
        if (sb->tab2) {
            uint32_t key;
            if (mode == MS_CASE_ASCII_INSENSITIVE)
                key = (uint32_t)fold[input[i]] |
                      ((uint32_t)fold[input[i + 1]] << 8);
            else
                key = load_u16le(input + i);
            uint32_t head = sb->tab2[key];
            if (head != MS_NO_PID &&
                emit_chain_exact(e->nxt, head, (uint32_t)i, (uint32_t)(i + 2),
                                 out))
                return -1;
        }
        if (sb->head3) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE
                               ? (uint32_t)fold[input[i]] |
                                 ((uint32_t)fold[input[i + 1]] << 8) |
                                 ((uint32_t)fold[input[i + 2]] << 16)
                               : signature_raw(input + i, 3);
            uint32_t hk = hash32(key);
            if (bloom_test(sb->bloom, sb->bloom_mask, hk)) {
                uint32_t pid = sb->head3[hk & (sb->cap3 - 1)];
                while (pid != MS_NO_PID) {
                    if (e->anchor[pid] == key &&
                        hit_push(out, pid, (uint32_t)i, (uint32_t)(i + 3)))
                        return -1;
                    pid = e->nxt[pid];
                }
            }
        }
        if (sb->head4) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE
                               ? signature_folded(input + i, 4, fold)
                               : load_u32le(input + i);
            uint32_t hk = hash32(key);
            if (bloom_test(sb->bloom, sb->bloom_mask, hk)) {
                uint32_t pid = sb->head4[hk & (sb->cap4 - 1)];
                while (pid != MS_NO_PID) {
                    if (e->anchor[pid] == key &&
                        verify_candidate(e, pid, input, i, len,
                                         mode == MS_CASE_ASCII_INSENSITIVE, out))
                        return -1;
                    pid = e->nxt[pid];
                }
            }
        }
    }

    /* Explicit scalar tail: the last up-to-three start positions. Guards
     * ensure no read past the buffer and no match for a pattern longer than
     * the remaining suffix. This is the segment a block/SIMD scanner can
     * otherwise skip; here it is scanned like every other position. */
    for (; i < len; ++i) {
        if (sb->tab1) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE ? fold[input[i]]
                                                             : input[i];
            uint32_t head = sb->tab1[key];
            if (head != MS_NO_PID &&
                emit_chain_exact(e->nxt, head, (uint32_t)i, (uint32_t)(i + 1),
                                 out))
                return -1;
        }
        if (sb->tab2 && i + 2 <= len) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE
                               ? (uint32_t)fold[input[i]] |
                                 ((uint32_t)fold[input[i + 1]] << 8)
                               : load_u16le(input + i);
            uint32_t head = sb->tab2[key];
            if (head != MS_NO_PID &&
                emit_chain_exact(e->nxt, head, (uint32_t)i, (uint32_t)(i + 2),
                                 out))
                return -1;
        }
        if (sb->head3 && i + 3 <= len) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE
                               ? (uint32_t)fold[input[i]] |
                                 ((uint32_t)fold[input[i + 1]] << 8) |
                                 ((uint32_t)fold[input[i + 2]] << 16)
                               : signature_raw(input + i, 3);
            uint32_t hk = hash32(key);
            if (bloom_test(sb->bloom, sb->bloom_mask, hk)) {
                uint32_t pid = sb->head3[hk & (sb->cap3 - 1)];
                while (pid != MS_NO_PID) {
                    if (e->anchor[pid] == key &&
                        hit_push(out, pid, (uint32_t)i, (uint32_t)(i + 3)))
                        return -1;
                    pid = e->nxt[pid];
                }
            }
        }
    }

    /* Zero-length patterns match at every offset including len. */
    for (uint32_t z = 0; z < sb->nempty; ++z) {
        uint32_t pid = sb->empty[z];
        for (size_t s = 0; s <= len; ++s) {
            if (hit_push(out, pid, (uint32_t)s, (uint32_t)s)) return -1;
        }
    }
    return 0;
}

/* Tight fast path for pattern sets that only use the raw direct tables
 * (all patterns have length 1 and/or 2). The hot loop is a single raw
 * indexed load per position with no hash, probe or class-dispatch overhead;
 * collision chains are walked only on actual table hits. */
static int scan_direct_tight(const ms_engine *e, const ms_sub *sb, int mode,
                             const uint8_t *input, size_t len,
                             ms_hit_vec *out) {
    const uint8_t *fold = e->fold;

    if (sb->tab1) {
        uint32_t *tab = sb->tab1;
        for (size_t i = 0; i < len; ++i) {
            uint32_t key = mode == MS_CASE_ASCII_INSENSITIVE ? fold[input[i]]
                                                             : input[i];
            uint32_t head = tab[key];
            if (head != MS_NO_PID &&
                emit_chain_exact(e->nxt, head, (uint32_t)i, (uint32_t)(i + 1),
                                 out))
                return -1;
        }
    }
    if (sb->tab2) {
        uint32_t *tab = sb->tab2;
        for (size_t i = 0; i + 2 <= len; ++i) {
            uint32_t key;
            if (mode == MS_CASE_ASCII_INSENSITIVE)
                key = (uint32_t)fold[input[i]] |
                      ((uint32_t)fold[input[i + 1]] << 8);
            else
                key = load_u16le(input + i);
            uint32_t head = tab[key];
            if (head != MS_NO_PID &&
                emit_chain_exact(e->nxt, head, (uint32_t)i, (uint32_t)(i + 2),
                                 out))
                return -1;
        }
    }
    return 0;
}

static int sub_is_direct_only(const ms_sub *sb) {
    return sb->head3 == NULL && sb->head4 == NULL && sb->bloom == NULL &&
           sb->nempty == 0 && (sb->tab1 != NULL || sb->tab2 != NULL);
}

/* ------------------------------------------------------------------ */
/* Public API                                                          */
/* ------------------------------------------------------------------ */

ms_scanner *ms_create(const ms_pattern *patterns, size_t n) {
    ms_scanner *sc = calloc(1, sizeof(*sc));
    if (!sc) {
        seterr("out of memory allocating scanner");
        return NULL;
    }
    if (pthread_rwlock_init(&sc->lock, NULL) != 0) {
        seterr("pthread_rwlock_init failed");
        free(sc);
        return NULL;
    }
    sc->generation = 1;
    sc->eng = engine_build(patterns, n);
    if (!sc->eng) {
        pthread_rwlock_destroy(&sc->lock);
        free(sc);
        return NULL;
    }
    return sc;
}

void ms_destroy(ms_scanner *sc) {
    if (!sc) return;
    pthread_rwlock_wrlock(&sc->lock);
    ms_engine *e = sc->eng;
    sc->eng = NULL;
    pthread_rwlock_unlock(&sc->lock);
    engine_destroy(e);
    pthread_rwlock_destroy(&sc->lock);
    free(sc);
}

int ms_replace(ms_scanner *sc, const ms_pattern *patterns, size_t n) {
    if (!sc) {
        seterr("null scanner");
        return -1;
    }
    ms_engine *next = engine_build(patterns, n);
    if (!next) return -1; /* old index stays active */

    pthread_rwlock_wrlock(&sc->lock);
    ms_engine *old = sc->eng;
    sc->eng = next;
    sc->generation++;
    pthread_rwlock_unlock(&sc->lock);

    engine_destroy(old);
    return 0;
}

int ms_scan(ms_scanner *sc, const uint8_t *input, size_t len,
            ms_hit_vec *out) {
    if (!sc || !out) {
        seterr("ms_scan: null scanner or output vector");
        return -1;
    }
    if (len > UINT32_MAX) {
        seterr("input length %zu exceeds the 32-bit position range", len);
        return -1;
    }
    if (len != 0 && !input) {
        seterr("ms_scan: null input with nonzero length");
        return -1;
    }

    pthread_rwlock_rdlock(&sc->lock);
    const ms_engine *e = sc->eng;
    int rc = 0;
    for (int mode = 0; mode < 2 && rc == 0; ++mode) {
        const ms_sub *sb = &e->sub[mode];
        if (sb->npat == 0) continue;
        const uint8_t *in = input ? input : (const uint8_t *)"";
        if (sub_is_direct_only(sb))
            rc = scan_direct_tight(e, sb, mode, in, len, out);
        else
            rc = scan_sub(e, sb, mode, in, len, out);
    }
    pthread_rwlock_unlock(&sc->lock);

    if (rc != 0) {
        seterr("out of memory collecting scan hits");
        return -1;
    }
    ms_sort_hits(out->items, out->n);
    return 0;
}

int ms_scan_alloc(ms_scanner *sc, const uint8_t *input, size_t len,
                  ms_hit **out_hits, size_t *out_n) {
    if (!out_hits || !out_n) {
        seterr("ms_scan_alloc: null output parameters");
        return -1;
    }
    *out_hits = NULL;
    *out_n = 0;
    ms_hit_vec vec;
    ms_hit_vec_init(&vec);
    if (ms_scan(sc, input, len, &vec) != 0) {
        ms_hit_vec_free(&vec);
        return -1;
    }
    *out_hits = vec.items; /* ownership transfers; free with ms_free_hits */
    *out_n = vec.n;
    return 0;
}

void ms_free_hits(ms_hit *hits) { free(hits); }

size_t ms_pattern_text_bytes(ms_scanner *sc) {
    if (!sc) return 0;
    pthread_rwlock_rdlock(&sc->lock);
    size_t v = sc->eng ? sc->eng->pattern_bytes : 0;
    pthread_rwlock_unlock(&sc->lock);
    return v;
}

size_t ms_index_bytes(ms_scanner *sc) {
    if (!sc) return 0;
    pthread_rwlock_rdlock(&sc->lock);
    size_t v = sc->eng ? sc->eng->index_bytes : 0;
    pthread_rwlock_unlock(&sc->lock);
    return v;
}

uint64_t ms_generation(ms_scanner *sc) {
    if (!sc) return 0;
    pthread_rwlock_rdlock(&sc->lock);
    uint64_t g = sc->generation;
    pthread_rwlock_unlock(&sc->lock);
    return g;
}
