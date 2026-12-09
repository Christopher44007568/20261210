// Batch exact edit-distance scoring for the editbatch Python package.
//
// The core is a byte-wise Levenshtein engine (insert/delete/substitute each
// cost 1, match cost 0). It exposes three result semantics, all computed by
// exact dynamic programming:
//
//   MODE_PREFIX_END (default, the delivered component contract):
//     For a pair (A, B) return (score, end) where
//       score = min_{0 <= k <= |B|} Lev(A, B[0:k])
//       end   = min { k : Lev(A, B[0:k]) == score }
//     i.e. the whole query A is aligned to a prefix of B and the unconsumed
//     suffix of B is free. `end` is the exclusive offset in B (numerically
//     the same as the 1-based position of the last consumed byte). Ties are
//     resolved deterministically by the earliest endpoint.
//
//   MODE_FULL: plain Levenshtein distance Lev(A, B); end = |B|.
//
//   MODE_SUBSTRING_END: approximate substring alignment (both ends of B are
//     free); score = min_j dp[|A|][j] with the dp[0][j] = 0 initialization,
//     end = earliest minimizing column. Provided as an additional entry point.
//
// No heuristic approximation is used. The only pruning is exact: a common
// prefix is anchored with its coordinate offset remapped, and endpoints whose
// length-difference lower bound cannot beat the current best are skipped.
// Every batch call uses per-pair local storage; there is no mutable global
// state, so batches are re-entrant and results are order-independent.

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <exception>
#include <thread>
#include <vector>

#if defined(__GNUC__) || defined(__clang__)
#define EB_EXPORT __attribute__((visibility("default")))
#else
#define EB_EXPORT
#endif

namespace editbatch {

constexpr int MODE_PREFIX_END = 0;
constexpr int MODE_FULL = 1;
constexpr int MODE_SUBSTRING_END = 2;

constexpr int EB_OK = 0;
constexpr int EB_E_NULL = -1;
constexpr int EB_E_COUNT = -2;
constexpr int EB_E_MODE = -3;
constexpr int EB_E_ALLOC = -4;
constexpr int EB_E_TOO_LARGE = -5;
constexpr int EB_E_EXCEPTION = -6;

constexpr int64_t kIntMax = 0x7fffffff;

struct EndScore {
    int score;
    size_t end;
};

// Standard Levenshtein distance over raw bytes. The rolling row is sized by
// the shorter sequence (distance is symmetric under swapping), giving O(min)
// working cells and a single in-place buffer.
int64_t levenshtein_bytes(const uint8_t* a, size_t n,
                          const uint8_t* b, size_t m) {
    if (n == 0) return static_cast<int64_t>(m);
    if (m == 0) return static_cast<int64_t>(n);

    const uint8_t* row_str;
    size_t row_len;
    const uint8_t* sweep_str;
    size_t sweep_len;
    if (m <= n) {
        row_str = b;
        row_len = m;
        sweep_str = a;
        sweep_len = n;
    } else {
        row_str = a;
        row_len = n;
        sweep_str = b;
        sweep_len = m;
    }

    std::vector<int> row(row_len + 1);
    for (size_t j = 0; j <= row_len; ++j) row[j] = static_cast<int>(j);

    for (size_t i = 1; i <= sweep_len; ++i) {
        int diag = row[0];
        row[0] = static_cast<int>(i);
        const uint8_t si = sweep_str[i - 1];
        for (size_t j = 1; j <= row_len; ++j) {
            const int up = row[j];          // dp[i-1][j]
            const int left = row[j - 1];    // dp[i][j-1]
            const int mismatch = (si != row_str[j - 1]) ? 1 : 0;
            int cur = diag + mismatch;       // match / substitute
            const int delete_cost = up + 1;
            const int insert_cost = left + 1;
            if (delete_cost < cur) cur = delete_cost;
            if (insert_cost < cur) cur = insert_cost;
            diag = up;
            row[j] = cur;
        }
    }
    return static_cast<int64_t>(row[row_len]);
}

// Exact common-prefix anchor. Stripping a shared prefix P is equivalence
// preserving for Levenshtein and for the endpoint-min problem: endpoints
// inside the prefix cannot beat the endpoint at |P|, and every stripped
// endpoint maps back with end += |P|. The remap is what keeps reported end
// positions correct for long common prefixes.
inline size_t anchor_common_prefix(const uint8_t*& a, size_t& n,
                                   const uint8_t*& b, size_t& m) {
    size_t prefix = 0;
    const size_t limit = (n < m) ? n : m;
    while (prefix < limit && a[prefix] == b[prefix]) ++prefix;
    a += prefix;
    b += prefix;
    n -= prefix;
    m -= prefix;
    return prefix;
}

// PREFIX_END and SUBSTRING_END share the endpoint-min sweep. `free_start`
// selects the substring initialization (dp[0][j] = 0) instead of the
// prefix initialization (dp[0][j] = j).
EndScore endpoint_score(const uint8_t* a, size_t n, const uint8_t* b,
                       size_t m, bool free_start) {
    size_t origin = 0;
    if (!free_start) origin = anchor_common_prefix(a, n, b, m);

    if (n == 0) {
        // PREFIX_END: the whole query was the anchored common prefix, so the
        // optimum is score 0 at the anchored end. SUBSTRING_END with an empty
        // query likewise reports (0, 0) in the stripped coordinates.
        return EndScore{0, origin};
    }

    // Endpoint k = 0 is always a candidate with cost |A| (delete all query
    // bytes). Strict `<` updates while scanning k ascending keep the earliest
    // endpoint on ties, which is the stable tie rule shared by every mode.
    EndScore best{static_cast<int>(n), 0};

    if (n <= m) {
        // Column sweep with one in-place vector over A (the shorter side):
        // after column j, col[n] equals d(j), the score for endpoint j.
        std::vector<int> col(n + 1);
        for (size_t i = 0; i <= n; ++i) col[i] = static_cast<int>(i);
        if (free_start) col[0] = 0;

        for (size_t j = 1; j <= m; ++j) {
            // Lower bound d(j) >= |n - j|. For j > n this grows as j - n;
            // once it exceeds the best score found so far, endpoint j and all
            // later endpoints are provably unable to improve or tie it.
            if (!free_start && j > n + static_cast<size_t>(best.score)) break;

            int diag = col[0];
            col[0] = free_start ? 0 : static_cast<int>(j);
            const uint8_t bj = b[j - 1];
            for (size_t i = 1; i <= n; ++i) {
                const int old_col_i = col[i];     // dp[i][j-1]
                const int up = col[i - 1];       // dp[i-1][j] (updated)
                const int mismatch = (a[i - 1] != bj) ? 1 : 0;
                int cur = diag + mismatch;
                const int delete_cost = up + 1;
                const int insert_cost = old_col_i + 1;
                if (delete_cost < cur) cur = delete_cost;
                if (insert_cost < cur) cur = insert_cost;
                diag = old_col_i;
                col[i] = cur;
            }
            const int current = col[n];
            if (current < best.score) {
                best.score = current;
                best.end = j;
            }
        }
    } else {
        // Row sweep with one in-place vector over B (the shorter side): the
        // final row holds d(k) for every endpoint k.
        std::vector<int> row(m + 1);
        if (free_start) {
            for (size_t j = 0; j <= m; ++j) row[j] = 0;
        } else {
            for (size_t j = 0; j <= m; ++j) row[j] = static_cast<int>(j);
        }

        for (size_t i = 1; i <= n; ++i) {
            int diag = row[0];
            row[0] = static_cast<int>(i);
            const uint8_t ai = a[i - 1];
            for (size_t j = 1; j <= m; ++j) {
                const int up = row[j];
                const int left = row[j - 1];
                const int mismatch = (ai != b[j - 1]) ? 1 : 0;
                int cur = diag + mismatch;
                const int delete_cost = up + 1;
                const int insert_cost = left + 1;
                if (delete_cost < cur) cur = delete_cost;
                if (insert_cost < cur) cur = insert_cost;
                diag = up;
                row[j] = cur;
            }
        }
        for (size_t k = 0; k <= m; ++k) {
            const int current = row[k];
            if (current < best.score) {
                best.score = current;
                best.end = k;
            }
        }
    }

    best.end += origin;
    return best;
}

struct PairInput {
    const uint8_t* a;
    size_t na;
    const uint8_t* b;
    size_t nb;
};

int process_pair(const PairInput& pair, int mode,
                int64_t& out_score, int64_t& out_end,
                int64_t& out_start) {
    if (pair.a == nullptr || pair.b == nullptr) return EB_E_NULL;
    if (pair.na > static_cast<size_t>(kIntMax) ||
        pair.nb > static_cast<size_t>(kIntMax)) {
        return EB_E_TOO_LARGE;
    }
    try {
        if (mode == MODE_FULL) {
            out_score = levenshtein_bytes(pair.a, pair.na, pair.b, pair.nb);
            out_end = static_cast<int64_t>(pair.nb);
            out_start = 0;
        } else if (mode == MODE_PREFIX_END) {
            const EndScore result = endpoint_score(
                pair.a, pair.na, pair.b, pair.nb, /*free_start=*/false);
            out_score = result.score;
            out_end = static_cast<int64_t>(result.end);
            out_start = 0;
        } else if (mode == MODE_SUBSTRING_END) {
            const EndScore result = endpoint_score(
                pair.a, pair.na, pair.b, pair.nb, /*free_start=*/true);
            out_score = result.score;
            out_end = static_cast<int64_t>(result.end);
            out_start = 0;
        } else {
            return EB_E_MODE;
        }
        return EB_OK;
    } catch (const std::bad_alloc&) {
        return EB_E_ALLOC;
    } catch (...) {
        return EB_E_EXCEPTION;
    }
}

void write_error(char* err_buf, size_t err_len, const char* message) {
    if (err_buf == nullptr || err_len == 0) return;
    std::snprintf(err_buf, err_len, "%s", message);
    err_buf[err_len - 1] = '\0';
}

}  // namespace editbatch

extern "C" {

EB_EXPORT const char* eb_version(void) { return "editbatch/1.0.0"; }

// Batch entry point. Pointer/length arrays describe `count` independent byte
// pairs. Output arrays receive one result per pair in input order. The call
// is stateless: all working storage is local to the call (and to each worker
// shard when threads > 1).
EB_EXPORT int eb_batch_score(
    const uint8_t* const* a_ptrs, const size_t* a_lens,
    const uint8_t* const* b_ptrs, const size_t* b_lens,
    size_t count, int mode, int threads,
    int64_t* out_score, int64_t* out_end, int64_t* out_start,
    char* err_buf, size_t err_len) {
    using namespace editbatch;

    if (count == 0) return EB_OK;
    if (a_ptrs == nullptr || a_lens == nullptr || b_ptrs == nullptr ||
        b_lens == nullptr || out_score == nullptr || out_end == nullptr) {
        write_error(err_buf, err_len, "editbatch: null pointer argument");
        return EB_E_NULL;
    }
    if (mode != MODE_PREFIX_END && mode != MODE_FULL &&
        mode != MODE_SUBSTRING_END) {
        write_error(err_buf, err_len, "editbatch: unknown mode");
        return EB_E_MODE;
    }
    if (threads < 1) threads = 1;

    try {
        std::vector<PairInput> pairs(count);
        for (size_t i = 0; i < count; ++i) {
            pairs[i] = PairInput{a_ptrs[i], a_lens[i], b_ptrs[i], b_lens[i]};
        }
        std::vector<int> status(count, EB_OK);

        auto run_shard = [&](size_t lo, size_t hi) {
            for (size_t i = lo; i < hi; ++i) {
                int64_t score = 0;
                int64_t end = 0;
                int64_t start = 0;
                const int code = process_pair(
                    pairs[i], mode, score, end, start);
                status[i] = code;
                if (code == EB_OK) {
                    out_score[i] = score;
                    out_end[i] = end;
                    if (out_start != nullptr) out_start[i] = start;
                }
            }
        };

        if (threads == 1 || count < 4) {
            run_shard(0, count);
        } else {
            unsigned hardware = std::thread::hardware_concurrency();
            int worker_count = threads;
            if (hardware != 0 &&
                worker_count > static_cast<int>(hardware)) {
                worker_count = static_cast<int>(hardware);
            }
            if (worker_count > static_cast<int>(count)) {
                worker_count = static_cast<int>(count);
            }
            const size_t shard = (count + static_cast<size_t>(worker_count) - 1) /
                                 static_cast<size_t>(worker_count);
            std::vector<std::thread> workers;
            workers.reserve(static_cast<size_t>(worker_count) - 1);
            for (int t = 1; t < worker_count; ++t) {
                const size_t lo = static_cast<size_t>(t) * shard;
                if (lo >= count) break;
                const size_t hi = (lo + shard < count) ? lo + shard : count;
                workers.emplace_back(run_shard, lo, hi);
            }
            run_shard(0, (shard < count) ? shard : count);
            for (std::thread& worker : workers) worker.join();
        }

        for (size_t i = 0; i < count; ++i) {
            if (status[i] != EB_OK) {
                write_error(err_buf, err_len,
                            "editbatch: a pair failed inside the native engine");
                return status[i];
            }
        }
        return EB_OK;
    } catch (const std::bad_alloc&) {
        write_error(err_buf, err_len, "editbatch: out of memory");
        return EB_E_ALLOC;
    } catch (...) {
        write_error(err_buf, err_len, "editbatch: internal exception");
        return EB_E_EXCEPTION;
    }
}

}  // extern "C"
