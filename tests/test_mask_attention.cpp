#include "maskattn/mask_attention.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

namespace {

int g_checks = 0;
int g_failures = 0;

#define MASK_CHECK(condition)                                                                     \
    do {                                                                                         \
        ++g_checks;                                                                              \
        if (!(condition)) {                                                                      \
            ++g_failures;                                                                        \
            std::cerr << "CHECK failed: " << __FILE__ << ':' << __LINE__ << " " #condition << '\n'; \
        }                                                                                        \
    } while (false)

struct Rng {
    std::uint64_t state = 0x123456789abcdef0ULL;

    explicit Rng(std::uint64_t seed) : state(seed) {}

    std::uint32_t next_u32() {
        std::uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return static_cast<std::uint32_t>(z ^ (z >> 31));
    }

    float uniform(float low, float high) {
        const float unit = static_cast<float>(next_u32() >> 8) / 16777216.0f;
        return low + (high - low) * unit;
    }
};

bool visible(const maskattn::Options& options, int batch, int head, int query, int key,
             int query_len, int key_len) {
    if (query >= query_len || key >= key_len) {
        return false;
    }
    if (options.causal && key > query) {
        return false;
    }
    if (options.keep_mask != nullptr) {
        std::size_t index;
        if (options.mask_per_head) {
            index = (static_cast<std::size_t>(batch) * options.heads + head) *
                        options.query_max * options.key_max +
                    static_cast<std::size_t>(query) * options.key_max + key;
        } else {
            index = static_cast<std::size_t>(batch) * options.query_max * options.key_max +
                    static_cast<std::size_t>(query) * options.key_max + key;
        }
        if (options.keep_mask[index] == 0) {
            return false;
        }
    }
    return true;
}

template <class T>
std::vector<double> reference_weights(const maskattn::Options& options,
                                      const std::vector<T>& q,
                                      const std::vector<T>& k) {
    const int batch = options.batch;
    const int heads = options.heads;
    const int query_max = options.query_max;
    const int key_max = options.key_max;
    const int dim = options.head_dim;
    const double scale = options.scale > 0.0
                             ? options.scale
                             : 1.0 / std::sqrt(static_cast<double>(dim));
    const std::size_t total =
        static_cast<std::size_t>(batch) * heads * query_max * key_max;
    std::vector<double> expected(total, 0.0);

    for (int b = 0; b < batch; ++b) {
        const int query_len = options.query_lengths == nullptr ? query_max : options.query_lengths[b];
        const int key_len = options.key_lengths == nullptr ? key_max : options.key_lengths[b];
        for (int h = 0; h < heads; ++h) {
            const std::size_t task = static_cast<std::size_t>(b) * heads + h;
            const T* q_plane = q.data() + task * query_max * dim;
            const T* k_plane = k.data() + task * key_max * dim;

            for (int i = 0; i < query_len; ++i) {
                std::vector<double> scores(key_max, -std::numeric_limits<double>::infinity());
                double maximum = -std::numeric_limits<double>::infinity();
                for (int j = 0; j < key_len; ++j) {
                    if (!visible(options, b, h, i, j, query_len, key_len)) {
                        continue;
                    }
                    double dot = 0.0;
                    const T* q_row = q_plane + static_cast<std::size_t>(i) * dim;
                    const T* k_row = k_plane + static_cast<std::size_t>(j) * dim;
                    for (int d = 0; d < dim; ++d) {
                        dot += static_cast<double>(q_row[d]) * static_cast<double>(k_row[d]);
                    }
                    scores[j] = dot * scale;
                    maximum = std::max(maximum, scores[j]);
                }

                const std::size_t row =
                    task * query_max * key_max + static_cast<std::size_t>(i) * key_max;
                if (!std::isfinite(maximum)) {
                    continue;
                }

                double denominator = 0.0;
                for (int j = 0; j < key_max; ++j) {
                    if (visible(options, b, h, i, j, query_len, key_len)) {
                        denominator += std::exp(scores[j] - maximum);
                    }
                }
                for (int j = 0; j < key_max; ++j) {
                    if (visible(options, b, h, i, j, query_len, key_len)) {
                        expected[row + j] = std::exp(scores[j] - maximum) / denominator;
                    }
                }
            }
        }
    }
    return expected;
}

struct Problem {
    maskattn::Options options;
    std::vector<int> query_lengths;
    std::vector<int> key_lengths;
    std::vector<unsigned char> mask;
    std::vector<float> q_float;
    std::vector<float> k_float;
    std::vector<double> q_double;
    std::vector<double> k_double;
    std::vector<double> expected_float;
    std::vector<double> expected_double;
};

Problem make_problem(int batch, int heads, int query_max, int key_max, int dim,
                    int key_block, int threads, Rng& rng,
                    bool variable_lengths = true, bool random_mask = false,
                    bool causal = false, bool extreme_padding = false,
                    float value_low = -2.0f, float value_high = 2.0f) {
    Problem problem;
    problem.options.batch = batch;
    problem.options.heads = heads;
    problem.options.query_max = query_max;
    problem.options.key_max = key_max;
    problem.options.head_dim = dim;
    problem.options.key_block = key_block;
    problem.options.threads = threads;
    problem.options.causal = causal;

    problem.query_lengths.resize(batch);
    problem.key_lengths.resize(batch);
    for (int b = 0; b < batch; ++b) {
        problem.query_lengths[b] = variable_lengths ? 1 + rng.next_u32() % query_max : query_max;
        problem.key_lengths[b] = variable_lengths ? rng.next_u32() % (key_max + 1) : key_max;
        if (problem.query_lengths[b] > query_max) problem.query_lengths[b] = query_max;
        if (problem.key_lengths[b] > key_max) problem.key_lengths[b] = key_max;
    }
    problem.options.query_lengths = problem.query_lengths.data();
    problem.options.key_lengths = problem.key_lengths.data();

    const std::size_t q_elements =
        static_cast<std::size_t>(batch) * heads * query_max * dim;
    const std::size_t k_elements =
        static_cast<std::size_t>(batch) * heads * key_max * dim;
    problem.q_float.resize(q_elements);
    problem.k_float.resize(k_elements);
    problem.q_double.resize(q_elements);
    problem.k_double.resize(k_elements);

    for (float& value : problem.q_float) value = rng.uniform(value_low, value_high);
    for (float& value : problem.k_float) value = rng.uniform(value_low, value_high);
    for (std::size_t i = 0; i < q_elements; ++i) {
        problem.q_double[i] = static_cast<double>(problem.q_float[i]);
    }
    for (std::size_t i = 0; i < k_elements; ++i) {
        problem.k_double[i] = static_cast<double>(problem.k_float[i]);
    }

    if (extreme_padding) {
        for (int b = 0; b < batch; ++b) {
            for (int h = 0; h < heads; ++h) {
                for (int j = problem.key_lengths[b]; j < key_max; ++j) {
                    float* row = problem.k_float.data() +
                                 (static_cast<std::size_t>(b) * heads + h) * key_max * dim +
                                 static_cast<std::size_t>(j) * dim;
                    for (int d = 0; d < dim; ++d) {
                        row[d] = ((j + d + h) & 1) ? 1.0e4f : -1.0e4f;
                    }
                }
            }
        }
        for (std::size_t i = 0; i < k_elements; ++i) {
            problem.k_double[i] = static_cast<double>(problem.k_float[i]);
        }
    }

    if (random_mask) {
        problem.mask.resize(static_cast<std::size_t>(batch) * heads * query_max * key_max);
        for (unsigned char& value : problem.mask) {
            value = (rng.next_u32() % 100 < 78) ? 1 : 0;
        }
        problem.options.keep_mask = problem.mask.data();
        problem.options.mask_per_head = true;
    }

    problem.expected_float = reference_weights<float>(problem.options, problem.q_float, problem.k_float);
    problem.expected_double =
        reference_weights<double>(problem.options, problem.q_double, problem.k_double);
    return problem;
}

double max_abs_error(const std::vector<float>& actual, const std::vector<double>& expected) {
    double result = 0.0;
    for (std::size_t i = 0; i < actual.size(); ++i) {
        result = std::max(result, std::abs(static_cast<double>(actual[i]) - expected[i]));
    }
    return result;
}

double max_abs_error_double(const std::vector<double>& actual,
                            const std::vector<double>& expected) {
    double result = 0.0;
    for (std::size_t i = 0; i < actual.size(); ++i) {
        result = std::max(result, std::abs(actual[i] - expected[i]));
    }
    return result;
}

double max_difference(const std::vector<float>& a, const std::vector<float>& b) {
    double result = 0.0;
    for (std::size_t i = 0; i < a.size(); ++i) {
        result = std::max(result, std::abs(static_cast<double>(a[i]) - b[i]));
    }
    return result;
}

void check_output_invariants(const Problem& problem, const std::vector<float>& output,
                             const std::string& label,
                             const maskattn::Options* invariant_options = nullptr) {
    const maskattn::Options& options =
        invariant_options != nullptr ? *invariant_options : problem.options;
    MASK_CHECK(output.size() == problem.expected_float.size());

    for (std::size_t i = 0; i < output.size(); ++i) {
        MASK_CHECK(std::isfinite(output[i]));
    }

    for (int b = 0; b < options.batch; ++b) {
        const int query_len = options.query_lengths[b];
        const int key_len = options.key_lengths[b];
        for (int h = 0; h < options.heads; ++h) {
            for (int i = 0; i < options.query_max; ++i) {
                double row_sum = 0.0;
                bool has_visible = false;
                const std::size_t row =
                    (static_cast<std::size_t>(b) * options.heads + h) * options.query_max *
                        options.key_max +
                    static_cast<std::size_t>(i) * options.key_max;

                for (int j = 0; j < options.key_max; ++j) {
                    const bool allowed = visible(options, b, h, i, j, query_len, key_len);
                    if (!allowed) {
                        MASK_CHECK(output[row + j] == 0.0f);
                    } else {
                        has_visible = true;
                        row_sum += output[row + j];
                    }
                }

                if (i < query_len) {
                    if (has_visible) {
                        MASK_CHECK(std::abs(row_sum - 1.0) < 2.0e-5);
                    } else {
                        MASK_CHECK(row_sum == 0.0);
                    }
                } else {
                    for (int j = 0; j < options.key_max; ++j) {
                        MASK_CHECK(output[row + j] == 0.0f);
                    }
                }
            }
        }
    }
    std::cout << "  invariants ok: " << label << '\n';
}

void test_basic_differential_and_chunks() {
    std::cout << "test_basic_differential_and_chunks\n";
    Rng rng(0x0123456789abcdefULL);
    Problem problem = make_problem(4, 3, 11, 19, 16, 5, 1, rng);
    const std::size_t total = problem.expected_float.size();

    std::vector<float> tiled(total);
    std::vector<float> full(total);
    auto tiled_result = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), tiled.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(tiled_result.ok);

    auto full_result = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), full.data(),
        maskattn::Method::FullMatrix);
    MASK_CHECK(full_result.ok);
    MASK_CHECK(tiled_result.all_masked_rows == full_result.all_masked_rows);

    const double tiled_error = max_abs_error(tiled, problem.expected_float);
    const double full_error = max_abs_error(full, problem.expected_float);
    std::cout << "  max abs error tiled=" << tiled_error << " full=" << full_error << '\n';
    MASK_CHECK(tiled_error < 1.0e-6);
    MASK_CHECK(full_error < 1.0e-6);
    check_output_invariants(problem, tiled, "tiled default block");
    check_output_invariants(problem, full, "full reference");

    const int blocks[] = {1, 2, 3, 7, 16, 31, 64, 128};
    for (int block : blocks) {
        maskattn::Options chunk_options = problem.options;
        chunk_options.key_block = block;
        std::vector<float> chunked(total);
        auto result = maskattn::computeWeightsFloat(
            chunk_options, problem.q_float.data(), problem.k_float.data(), chunked.data(),
            maskattn::Method::TiledOnline);
        MASK_CHECK(result.ok);
        const double error = max_abs_error(chunked, problem.expected_float);
        const double change = max_difference(chunked, tiled);
        std::cout << "  block=" << block << " ref_error=" << error
                  << " vs_default=" << change << '\n';
        MASK_CHECK(error < 1.0e-6);
        MASK_CHECK(change < 1.0e-6);
        check_output_invariants(problem, chunked, "block " + std::to_string(block));
    }
}

void test_edge_masks_and_tails() {
    std::cout << "test_edge_masks_and_tails\n";
    Rng rng(0xabcdef0123456789ULL);

    Problem edge = make_problem(3, 2, 1, 8, 4, 1, 1, rng, false, false, false, false);
    edge.key_lengths[0] = 0;
    edge.key_lengths[1] = 8;
    edge.key_lengths[2] = 3;
    edge.options.key_lengths = edge.key_lengths.data();
    edge.mask.assign(static_cast<std::size_t>(3) * 2 * 1 * 8, 1);
    for (int h = 0; h < 2; ++h) {
        std::size_t index = (static_cast<std::size_t>(1) * 2 + h) * 1 * 8;
        for (int j = 0; j < 8; ++j) edge.mask[index + j] = 0;
    }
    edge.options.keep_mask = edge.mask.data();
    edge.expected_float = reference_weights<float>(edge.options, edge.q_float, edge.k_float);

    std::vector<float> output(edge.expected_float.size());
    auto result = maskattn::computeWeightsFloat(
        edge.options, edge.q_float.data(), edge.k_float.data(), output.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(result.ok);
    MASK_CHECK(result.all_masked_rows == 4);
    MASK_CHECK(max_abs_error(output, edge.expected_float) < 1.0e-6);
    check_output_invariants(edge, output, "all-masked rows");
    for (std::size_t i = 0; i < output.size(); ++i) MASK_CHECK(std::isfinite(output[i]));

    Problem tails = make_problem(8, 1, 2, 257, 3, 64, 1, rng, false);
    const int lengths[8] = {0, 1, 2, 3, 7, 31, 65, 257};
    for (int b = 0; b < 8; ++b) tails.key_lengths[b] = lengths[b];
    tails.options.key_lengths = tails.key_lengths.data();
    tails.expected_float =
        reference_weights<float>(tails.options, tails.q_float, tails.k_float);

    const int blocks[] = {1, 2, 3, 5, 7, 64, 128, 256};
    for (int block : blocks) {
        tails.options.key_block = block;
        std::vector<float> output_tail(tails.expected_float.size());
        auto tail_result = maskattn::computeWeightsFloat(
            tails.options, tails.q_float.data(), tails.k_float.data(), output_tail.data(),
            maskattn::Method::TiledOnline);
        MASK_CHECK(tail_result.ok);
        MASK_CHECK(max_abs_error(output_tail, tails.expected_float) < 1.0e-6);
        check_output_invariants(tails, output_tail, "tail block " + std::to_string(block));
    }
}

void test_zero_query_length() {
    std::cout << "test_zero_query_length\n";
    maskattn::Options options;
    options.batch = 1;
    options.heads = 1;
    options.query_max = 2;
    options.key_max = 3;
    options.head_dim = 2;
    options.key_block = 1;
    int query_length = 0;
    int key_length = 3;
    options.query_lengths = &query_length;
    options.key_lengths = &key_length;

    std::vector<float> q(2 * 2, 1.0f);
    std::vector<float> k(3 * 2, 0.5f);
    std::vector<float> tiled_output(2 * 3, 99.0f);
    std::vector<float> full_output(2 * 3, 99.0f);

    auto tiled = maskattn::computeWeightsFloat(
        options, q.data(), k.data(), tiled_output.data(),
        maskattn::Method::TiledOnline);
    auto full = maskattn::computeWeightsFloat(
        options, q.data(), k.data(), full_output.data(),
        maskattn::Method::FullMatrix);
    MASK_CHECK(tiled.ok && full.ok);
    MASK_CHECK(tiled.valid_query_rows == 0);
    MASK_CHECK(full.valid_query_rows == 0);
    for (float value : tiled_output) MASK_CHECK(value == 0.0f);
    for (float value : full_output) MASK_CHECK(value == 0.0f);
}

void test_padding_extreme_and_structured_masks() {
    std::cout << "test_padding_extreme_and_structured_masks\n";
    Rng rng(0x55aa55aa55aa55aaULL);

    Problem padding = make_problem(2, 1, 3, 16, 8, 7, 1, rng, true, false, false, true,
                                   -1.0f, 1.0f);
    padding.key_lengths[0] = 5;
    padding.key_lengths[1] = 13;
    padding.query_lengths[0] = 2;
    padding.query_lengths[1] = 3;
    padding.options.key_lengths = padding.key_lengths.data();
    padding.options.query_lengths = padding.query_lengths.data();
    padding.expected_float =
        reference_weights<float>(padding.options, padding.q_float, padding.k_float);

    std::vector<float> output(padding.expected_float.size());
    auto result = maskattn::computeWeightsFloat(
        padding.options, padding.q_float.data(), padding.k_float.data(), output.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(result.ok);
    MASK_CHECK(max_abs_error(output, padding.expected_float) < 1.0e-6);
    check_output_invariants(padding, output, "extreme padding");

    Problem structured = make_problem(2, 4, 9, 9, 16, 4, 1, rng, false, true, true);
    std::vector<float> structured_output(structured.expected_float.size());
    auto structured_result = maskattn::computeWeightsFloat(
        structured.options, structured.q_float.data(), structured.k_float.data(),
        structured_output.data(), maskattn::Method::TiledOnline);
    MASK_CHECK(structured_result.ok);
    MASK_CHECK(max_abs_error(structured_output, structured.expected_float) < 1.0e-6);
    check_output_invariants(structured, structured_output, "causal random mask");

    maskattn::Options broadcast_options = structured.options;
    broadcast_options.mask_per_head = false;
    std::vector<unsigned char> broadcast_mask(
        static_cast<std::size_t>(2) * 9 * 9, 1);
    for (std::size_t i = 0; i < broadcast_mask.size(); i += 5) broadcast_mask[i] = 0;
    broadcast_options.keep_mask = broadcast_mask.data();
    structured.expected_float =
        reference_weights<float>(broadcast_options, structured.q_float, structured.k_float);
    std::vector<float> broadcast_output(structured.expected_float.size());
    auto broadcast_result = maskattn::computeWeightsFloat(
        broadcast_options, structured.q_float.data(), structured.k_float.data(),
        broadcast_output.data(), maskattn::Method::TiledOnline);
    MASK_CHECK(broadcast_result.ok);
    MASK_CHECK(max_abs_error(broadcast_output, structured.expected_float) < 1.0e-6);
    check_output_invariants(structured, broadcast_output, "broadcast mask",
                            &broadcast_options);
}

void test_double_and_thread_determinism() {
    std::cout << "test_double_and_thread_determinism\n";
    Rng rng(0x0f0f0f0f0f0f0f0fULL);
    Problem problem = make_problem(4, 4, 33, 129, 16, 17, 1, rng, true, true);

    std::vector<double> serial(problem.expected_double.size());
    auto serial_result = maskattn::computeWeightsDouble(
        problem.options, problem.q_double.data(), problem.k_double.data(), serial.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(serial_result.ok);
    MASK_CHECK(max_abs_error_double(serial, problem.expected_double) < 1.0e-10);

    maskattn::Options threaded_options = problem.options;
    threaded_options.threads = 4;
    std::vector<double> threaded(serial.size());
    auto threaded_result = maskattn::computeWeightsDouble(
        threaded_options, problem.q_double.data(), problem.k_double.data(), threaded.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(threaded_result.ok);
    MASK_CHECK(serial == threaded);

    std::vector<float> float_serial(problem.expected_float.size());
    auto float_result = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), float_serial.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(float_result.ok);
    MASK_CHECK(max_abs_error(float_serial, problem.expected_float) < 1.0e-6);
}

void test_validation_and_memory_ratio() {
    std::cout << "test_validation_and_memory_ratio\n";
    maskattn::Options bad;
    bad.batch = 0;
    float dummy = 0.0f;
    auto bad_result = maskattn::computeWeightsFloat(bad, &dummy, &dummy, &dummy);
    MASK_CHECK(!bad_result.ok);

    maskattn::Options null_options;
    null_options.batch = 1;
    null_options.heads = 1;
    null_options.query_max = 1;
    null_options.key_max = 1;
    null_options.head_dim = 1;
    auto null_result = maskattn::computeWeightsFloat(null_options, nullptr, nullptr, nullptr);
    MASK_CHECK(!null_result.ok);

    Rng rng(0x7777777777777777ULL);
    Problem problem = make_problem(2, 2, 64, 256, 32, 64, 1, rng, false);
    std::vector<float> output(problem.expected_float.size());
    auto tiled = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), output.data(),
        maskattn::Method::TiledOnline);
    auto full = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), output.data(),
        maskattn::Method::FullMatrix);
    MASK_CHECK(tiled.ok && full.ok);
    std::cout << "  memory tiled=" << tiled.memory.counted_peak_bytes
              << " full=" << full.memory.counted_peak_bytes
              << " ratio=" << static_cast<double>(tiled.memory.counted_peak_bytes) /
                                  full.memory.counted_peak_bytes
              << '\n';
    MASK_CHECK(tiled.memory.counted_peak_bytes * 100 <
                full.memory.counted_peak_bytes * 60);

    problem.options.threads = 4;
    auto threaded = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), output.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(threaded.ok);
    MASK_CHECK(threaded.memory.counted_peak_bytes * 100 <
               full.memory.counted_peak_bytes * 60);
}

void test_large_random_differential() {
    std::cout << "test_large_random_differential\n";
    Rng rng(0x4c41524745534545ULL);
    Problem problem = make_problem(2, 4, 128, 512, 64, 64, 1, rng, true, true);
    const std::size_t total = problem.expected_float.size();

    std::vector<float> tiled(total);
    std::vector<float> tiled_tail(total);
    std::vector<float> full(total);

    auto tiled_result = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), tiled.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(tiled_result.ok);
    auto full_result = maskattn::computeWeightsFloat(
        problem.options, problem.q_float.data(), problem.k_float.data(), full.data(),
        maskattn::Method::FullMatrix);
    MASK_CHECK(full_result.ok);

    maskattn::Options tail_options = problem.options;
    tail_options.key_block = 97;
    auto tail_result = maskattn::computeWeightsFloat(
        tail_options, problem.q_float.data(), problem.k_float.data(), tiled_tail.data(),
        maskattn::Method::TiledOnline);
    MASK_CHECK(tail_result.ok);

    const double tiled_error = max_abs_error(tiled, problem.expected_float);
    const double full_error = max_abs_error(full, problem.expected_float);
    const double tail_error = max_abs_error(tiled_tail, problem.expected_float);
    const double chunk_change = max_difference(tiled, tiled_tail);
    std::cout << "  large errors tiled=" << tiled_error << " full=" << full_error
              << " tail_block=" << tail_error << " block_change=" << chunk_change << '\n';
    MASK_CHECK(tiled_error < 1.0e-6);
    MASK_CHECK(full_error < 1.0e-6);
    MASK_CHECK(tail_error < 1.0e-6);
    MASK_CHECK(chunk_change < 1.0e-6);
    check_output_invariants(problem, tiled, "large random");
    check_output_invariants(problem, tiled_tail, "large random odd block", &tail_options);
}

}  // namespace

int main() {
    std::cout << "maskattn " << maskattn::version() << " tests\n";
    test_basic_differential_and_chunks();
    test_edge_masks_and_tails();
    test_zero_query_length();
    test_padding_extreme_and_structured_masks();
    test_double_and_thread_determinism();
    test_large_random_differential();
    test_validation_and_memory_ratio();

    std::cout << "\n" << g_checks << " checks, " << g_failures << " failures\n";
    return g_failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
