#include "maskattn/mask_attention.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <exception>
#include <limits>
#include <type_traits>
#include <thread>
#include <vector>

namespace maskattn {

namespace {

Result invalidArgument(const std::string& message) {
    return Result{false, 1, message, 0, 0, MemoryStats{}};
}

bool validOptions(const Options& options, const void* q, const void* k, const void* weights) {
    if (options.batch <= 0 || options.heads <= 0 || options.query_max <= 0 ||
        options.key_max <= 0 || options.head_dim <= 0) {
        return false;
    }
    if (options.key_block <= 0 || options.threads < 0 || options.scale < 0.0) {
        return false;
    }
    if (q == nullptr || k == nullptr || weights == nullptr) {
        return false;
    }
    if (options.query_lengths != nullptr) {
        for (int b = 0; b < options.batch; ++b) {
            if (options.query_lengths[b] < 0 || options.query_lengths[b] > options.query_max) {
                return false;
            }
        }
    }
    if (options.key_lengths != nullptr) {
        for (int b = 0; b < options.batch; ++b) {
            if (options.key_lengths[b] < 0 || options.key_lengths[b] > options.key_max) {
                return false;
            }
        }
    }
    return true;
}

int queryLength(const Options& options, int batch) {
    return options.query_lengths == nullptr ? options.query_max : options.query_lengths[batch];
}

int keyLength(const Options& options, int batch) {
    return options.key_lengths == nullptr ? options.key_max : options.key_lengths[batch];
}

bool visibleKey(const Options& options, int batch, int head, int query, int key,
                int query_len, int key_len) {
    if (query >= query_len || key >= key_len) {
        return false;
    }
    if (options.causal && key > query) {
        return false;
    }
    if (options.keep_mask != nullptr) {
        std::size_t mask_index;
        if (options.mask_per_head) {
            mask_index = (static_cast<std::size_t>(batch) * options.heads + head) *
                             options.query_max * options.key_max +
                         static_cast<std::size_t>(query) * options.key_max + key;
        } else {
            mask_index = static_cast<std::size_t>(batch) * options.query_max * options.key_max +
                         static_cast<std::size_t>(query) * options.key_max + key;
        }
        if (options.keep_mask[mask_index] == 0) {
            return false;
        }
    }
    return true;
}

template <class T>
T scoreDot(const T* query_row, const T* key_row, int head_dim, double scale) {
    if constexpr (std::is_same_v<T, float>) {
        float accumulator_0 = 0.0f;
        float accumulator_1 = 0.0f;
        float accumulator_2 = 0.0f;
        float accumulator_3 = 0.0f;
        int d = 0;
#pragma GCC ivdep
        for (; d + 4 <= head_dim; d += 4) {
            accumulator_0 += query_row[d] * key_row[d];
            accumulator_1 += query_row[d + 1] * key_row[d + 1];
            accumulator_2 += query_row[d + 2] * key_row[d + 2];
            accumulator_3 += query_row[d + 3] * key_row[d + 3];
        }
        for (; d < head_dim; ++d) {
            accumulator_0 += query_row[d] * key_row[d];
        }
        const float dot = (accumulator_0 + accumulator_1) + (accumulator_2 + accumulator_3);
        return dot * static_cast<float>(scale);
    }

    double accumulator_0 = 0.0;
    double accumulator_1 = 0.0;
    double accumulator_2 = 0.0;
    double accumulator_3 = 0.0;

    int d = 0;
    for (; d + 4 <= head_dim; d += 4) {
        accumulator_0 += static_cast<double>(query_row[d]) * static_cast<double>(key_row[d]);
        accumulator_1 += static_cast<double>(query_row[d + 1]) * static_cast<double>(key_row[d + 1]);
        accumulator_2 += static_cast<double>(query_row[d + 2]) * static_cast<double>(key_row[d + 2]);
        accumulator_3 += static_cast<double>(query_row[d + 3]) * static_cast<double>(key_row[d + 3]);
    }
    for (; d < head_dim; ++d) {
        accumulator_0 += static_cast<double>(query_row[d]) * static_cast<double>(key_row[d]);
    }

    const double dot = (accumulator_0 + accumulator_1) + (accumulator_2 + accumulator_3);
    return static_cast<T>(dot * scale);
}

struct WorkerScratch {
    std::vector<float> tile_float;
    std::vector<double> tile_double;
    std::vector<double> block_max;
};

template <class T>
void runTiledPlane(const Options& options, const T* q, const T* k, T* weights,
                   int task, double scale, WorkerScratch& scratch,
                   std::atomic<std::size_t>& valid_rows,
                   std::atomic<std::size_t>& all_masked_rows) {
    const int batch = task / options.heads;
    const int head = task % options.heads;
    const int query_len = queryLength(options, batch);
    const int key_len = keyLength(options, batch);
    const int block = options.key_block;
    const int block_count = (key_len + block - 1) / block;
    const std::size_t plane = static_cast<std::size_t>(options.query_max) * options.key_max;
    const std::size_t plane_offset = static_cast<std::size_t>(task) * plane;

    std::fill(weights + plane_offset, weights + plane_offset + plane, T{0});

    if constexpr (std::is_same_v<T, float>) {
        scratch.tile_float.resize(static_cast<std::size_t>(block));
    } else {
        scratch.tile_double.resize(static_cast<std::size_t>(block));
    }
    scratch.block_max.assign(static_cast<std::size_t>(block_count),
                              -std::numeric_limits<double>::infinity());

    const T* query_plane =
        q + (static_cast<std::size_t>(task) * options.query_max * options.head_dim);
    const T* key_plane =
        k + (static_cast<std::size_t>(task) * options.key_max * options.head_dim);

    for (int query = 0; query < query_len; ++query) {
        const T* query_row = query_plane + static_cast<std::size_t>(query) * options.head_dim;
        double running_max = -std::numeric_limits<double>::infinity();
        double running_sum = 0.0;

        for (int block_index = 0; block_index < block_count; ++block_index) {
            const int key_begin = block_index * block;
            const int key_end = std::min(key_len, key_begin + block);
            double block_max = -std::numeric_limits<double>::infinity();

            for (int key = key_begin; key < key_end; ++key) {
                const int relative = key - key_begin;
                if (!visibleKey(options, batch, head, query, key, query_len, key_len)) {
                    if constexpr (std::is_same_v<T, float>) {
                        scratch.tile_float[relative] = T{0};
                    } else {
                        scratch.tile_double[relative] = T{0};
                    }
                    continue;
                }

                const T score = scoreDot<T>(
                    query_row, key_plane + static_cast<std::size_t>(key) * options.head_dim,
                    options.head_dim, scale);
                if constexpr (std::is_same_v<T, float>) {
                    scratch.tile_float[relative] = score;
                } else {
                    scratch.tile_double[relative] = score;
                }
                block_max = std::max(block_max, static_cast<double>(score));
            }

            scratch.block_max[block_index] = block_max;
            if (!std::isfinite(block_max)) {
                continue;
            }

            double relative_sum = 0.0;
            for (int key = key_begin; key < key_end; ++key) {
                const int relative = key - key_begin;
                const std::size_t output_index =
                    plane_offset + static_cast<std::size_t>(query) * options.key_max + key;

                if (!visibleKey(options, batch, head, query, key, query_len, key_len)) {
                    weights[output_index] = T{0};
                    continue;
                }

                const double score = [&]() {
                    if constexpr (std::is_same_v<T, float>) {
                        return static_cast<double>(scratch.tile_float[relative]);
                    } else {
                        return static_cast<double>(scratch.tile_double[relative]);
                    }
                }();
                const double relative_weight = std::exp(score - block_max);
                relative_sum += relative_weight;
                weights[output_index] = static_cast<T>(relative_weight);
            }

            const double new_max = std::max(running_max, block_max);
            if (!std::isfinite(running_max)) {
                running_sum = relative_sum;
            } else {
                running_sum = running_sum * std::exp(running_max - new_max) +
                              relative_sum * std::exp(block_max - new_max);
            }
            running_max = new_max;
        }

        const std::size_t row_offset =
            plane_offset + static_cast<std::size_t>(query) * options.key_max;

        if (std::isfinite(running_max) && running_sum > 0.0) {
            const double inverse_sum = 1.0 / running_sum;
            for (int block_index = 0; block_index < block_count; ++block_index) {
                const double block_max = scratch.block_max[block_index];
                if (!std::isfinite(block_max)) {
                    continue;
                }

                const double correction =
                    std::exp(block_max - running_max) * inverse_sum;
                const int key_begin = block_index * block;
                const int key_end = std::min(key_len, key_begin + block);

                for (int key = key_begin; key < key_end; ++key) {
                    if (!visibleKey(options, batch, head, query, key, query_len, key_len)) {
                        weights[row_offset + key] = T{0};
                        continue;
                    }
                    const double stored_relative =
                        static_cast<double>(weights[row_offset + key]);
                    weights[row_offset + key] =
                        static_cast<T>(stored_relative * correction);
                }
            }
            valid_rows.fetch_add(1, std::memory_order_relaxed);
        } else {
            std::fill(weights + row_offset, weights + row_offset + options.key_max, T{0});
            all_masked_rows.fetch_add(1, std::memory_order_relaxed);
            valid_rows.fetch_add(1, std::memory_order_relaxed);
        }
    }
}

template <class T>
Result computeTiled(const Options& options, const T* q, const T* k, T* weights,
                    double scale) {
    const std::size_t task_count =
        static_cast<std::size_t>(options.batch) * options.heads;
    const int wanted_threads = options.threads > 0 ? options.threads : 1;
    const int worker_count = std::min(wanted_threads, static_cast<int>(task_count));

    std::vector<WorkerScratch> scratches(static_cast<std::size_t>(worker_count));
    std::atomic<std::size_t> valid_rows{0};
    std::atomic<std::size_t> all_masked_rows{0};

    auto run_range = [&](int worker, std::size_t begin, std::size_t end) {
        for (std::size_t task = begin; task < end; ++task) {
            runTiledPlane<T>(options, q, k, weights, static_cast<int>(task), scale,
                             scratches[static_cast<std::size_t>(worker)],
                             valid_rows, all_masked_rows);
        }
    };

    if (worker_count == 1) {
        run_range(0, 0, task_count);
    } else {
        std::vector<std::thread> workers;
        workers.reserve(static_cast<std::size_t>(worker_count));
        for (int worker = 0; worker < worker_count; ++worker) {
            const std::size_t begin = task_count * static_cast<std::size_t>(worker) /
                                      static_cast<std::size_t>(worker_count);
            const std::size_t end = task_count * static_cast<std::size_t>(worker + 1) /
                                    static_cast<std::size_t>(worker_count);
            workers.emplace_back(run_range, worker, begin, end);
        }
        for (std::thread& thread : workers) {
            thread.join();
        }
    }

    const std::size_t output_elements =
        task_count * options.query_max * options.key_max;
    const std::size_t block_max_count =
        (options.key_max + options.key_block - 1) / options.key_block;
    const std::size_t per_worker_scratch =
        static_cast<std::size_t>(options.key_block) * sizeof(T) +
        block_max_count * sizeof(double);

    MemoryStats memory;
    memory.output_bytes = output_elements * sizeof(T);
    memory.scratch_peak_bytes = per_worker_scratch * static_cast<std::size_t>(worker_count);
    memory.counted_peak_bytes = memory.output_bytes + memory.scratch_peak_bytes;

    return Result{true, 0, "", valid_rows.load(), all_masked_rows.load(), memory};
}

template <class T>
Result computeFullMatrix(const Options& options, const T* q, const T* k, T* weights,
                         double scale) {
    const std::size_t task_count =
        static_cast<std::size_t>(options.batch) * options.heads;
    const std::size_t plane = static_cast<std::size_t>(options.query_max) * options.key_max;
    const std::size_t total = task_count * plane;

    std::fill(weights, weights + total, T{0});
    std::vector<T> scores(total);

    for (std::size_t task = 0; task < task_count; ++task) {
        const T* query_plane =
            q + task * options.query_max * options.head_dim;
        const T* key_plane =
            k + task * options.key_max * options.head_dim;

        for (int query = 0; query < options.query_max; ++query) {
            const T* query_row = query_plane + static_cast<std::size_t>(query) * options.head_dim;
            T* score_row = scores.data() + task * plane +
                           static_cast<std::size_t>(query) * options.key_max;
            for (int key = 0; key < options.key_max; ++key) {
                score_row[key] = scoreDot<T>(
                    query_row, key_plane + static_cast<std::size_t>(key) * options.head_dim,
                    options.head_dim, scale);
            }
        }
    }

    std::size_t valid_rows = 0;
    std::size_t all_masked_rows = 0;

    for (std::size_t task = 0; task < task_count; ++task) {
        const int batch = static_cast<int>(task / options.heads);
        const int head = static_cast<int>(task % options.heads);
        const int query_len = queryLength(options, batch);
        const int key_len = keyLength(options, batch);
        T* output_plane = weights + task * plane;
        const T* score_plane = scores.data() + task * plane;

        for (int query = 0; query < query_len; ++query) {
            const T* score_row =
                score_plane + static_cast<std::size_t>(query) * options.key_max;
            T* output_row =
                output_plane + static_cast<std::size_t>(query) * options.key_max;

            double row_max = -std::numeric_limits<double>::infinity();
            for (int key = 0; key < options.key_max; ++key) {
                if (visibleKey(options, batch, head, query, key, query_len, key_len)) {
                    row_max = std::max(row_max, static_cast<double>(score_row[key]));
                }
            }

            if (!std::isfinite(row_max)) {
                std::fill(output_row, output_row + options.key_max, T{0});
                ++all_masked_rows;
                ++valid_rows;
                continue;
            }

            double denominator = 0.0;
            for (int key = 0; key < options.key_max; ++key) {
                if (!visibleKey(options, batch, head, query, key, query_len, key_len)) {
                    output_row[key] = T{0};
                    continue;
                }
                const T relative = static_cast<T>(
                    std::exp(static_cast<double>(score_row[key]) - row_max));
                scores[task * plane + static_cast<std::size_t>(query) * options.key_max + key] =
                    relative;
                denominator += static_cast<double>(relative);
            }

            const double inverse_denominator = 1.0 / denominator;
            for (int key = 0; key < options.key_max; ++key) {
                if (!visibleKey(options, batch, head, query, key, query_len, key_len)) {
                    output_row[key] = T{0};
                    continue;
                }
                output_row[key] = static_cast<T>(
                    static_cast<double>(score_row[key]) * inverse_denominator);
            }
            ++valid_rows;
        }
    }

    MemoryStats memory;
    memory.output_bytes = total * sizeof(T);
    memory.intermediate_bytes = total * sizeof(T);
    memory.counted_peak_bytes = memory.output_bytes + memory.intermediate_bytes;

    return Result{true, 0, "", valid_rows, all_masked_rows, memory};
}

template <class T>
Result computeImpl(const Options& options, const T* q, const T* k, T* weights,
                   Method method) {
    if (!validOptions(options, static_cast<const void*>(q), static_cast<const void*>(k),
                      static_cast<const void*>(weights))) {
        return invalidArgument("invalid mask attention options or null tensor pointer");
    }

    const double scale = options.scale > 0.0
                             ? options.scale
                             : 1.0 / std::sqrt(static_cast<double>(options.head_dim));
    try {
        if (method == Method::TiledOnline) {
            return computeTiled<T>(options, q, k, weights, scale);
        }
        return computeFullMatrix<T>(options, q, k, weights, scale);
    } catch (const std::exception& error) {
        return Result{false, 2, std::string("mask attention computation failed: ") + error.what(),
                      0, 0, MemoryStats{}};
    } catch (...) {
        return Result{false, 3, "mask attention computation failed with an unknown exception",
                      0, 0, MemoryStats{}};
    }
}

}  // namespace

Result computeWeightsFloat(const Options& options, const float* q, const float* k,
                           float* weights, Method method) {
    return computeImpl<float>(options, q, k, weights, method);
}

Result computeWeightsDouble(const Options& options, const double* q, const double* k,
                            double* weights, Method method) {
    return computeImpl<double>(options, q, k, weights, method);
}

const char* version() {
    return "maskattn-1.0.0";
}

}  // namespace maskattn
