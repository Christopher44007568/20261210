#ifndef MASKATTN_MASK_ATTENTION_HPP
#define MASKATTN_MASK_ATTENTION_HPP

#include <cstddef>
#include <cstdint>
#include <string>

namespace maskattn {

enum class Method {
    TiledOnline,
    FullMatrix,
};

// All tensor dimensions are in elements and use compact row-major layout:
// q: [batch, heads, query_max, head_dim]
// k: [batch, heads, key_max, head_dim]
// weights: [batch, heads, query_max, key_max]
//
// query_lengths[b] / key_lengths[b] describe valid prefixes. Positions after a
// length are padding and never participate in scoring or normalization.
//
// When keep_mask is non-null, a nonzero byte means the key is visible. If
// mask_per_head is true its shape is [batch, heads, query_max, key_max];
// otherwise it is [batch, query_max, key_max] and is broadcast over heads.
struct Options {
    int batch = 1;
    int heads = 1;
    int query_max = 1;
    int key_max = 1;
    int head_dim = 1;

    // Non-positive means 1 / sqrt(head_dim).
    double scale = 0.0;

    // Number of key columns processed by one online block. The final block is
    // handled with its actual remainder.
    int key_block = 64;

    // Worker count for independent (batch, head) planes. 1 keeps the default
    // path single-threaded and deterministic.
    int threads = 1;

    const int* query_lengths = nullptr;
    const int* key_lengths = nullptr;

    const unsigned char* keep_mask = nullptr;
    bool mask_per_head = true;
    bool causal = false;
};

struct MemoryStats {
    std::size_t output_bytes = 0;
    std::size_t intermediate_bytes = 0;
    std::size_t scratch_peak_bytes = 0;
    std::size_t counted_peak_bytes = 0;
};

struct Result {
    bool ok = false;
    int status_code = 0;
    std::string message;

    std::size_t valid_query_rows = 0;
    std::size_t all_masked_rows = 0;

    MemoryStats memory;
};

Result computeWeightsFloat(const Options& options,
                          const float* q,
                          const float* k,
                          float* weights,
                          Method method = Method::TiledOnline);

Result computeWeightsDouble(const Options& options,
                            const double* q,
                            const double* k,
                            double* weights,
                            Method method = Method::TiledOnline);

const char* version();

}  // namespace maskattn

#endif
