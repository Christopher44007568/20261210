#ifndef STABLE_PARTITION_STABLE_PARTITION_HPP
#define STABLE_PARTITION_STABLE_PARTITION_HPP

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <functional>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

#if defined(__x86_64__) || defined(_M_X64)
#include <emmintrin.h>
#endif

namespace stable_partition {

inline constexpr std::size_t kDefaultBlockRecords = 4096;
inline constexpr unsigned kDefaultMaxThreads = 16;

enum class Status : std::uint8_t {
    Ok = 0,
    PredicateError = 1,
    InvalidArgument = 2,
};

inline const char* status_name(Status status) noexcept {
    switch (status) {
        case Status::Ok:
            return "ok";
        case Status::PredicateError:
            return "predicate_error";
        case Status::InvalidArgument:
            return "invalid_argument";
    }
    return "unknown";
}

struct Options {
    unsigned threads = 0;
    std::size_t block_records = kDefaultBlockRecords;
};

struct ErrorInfo {
    std::size_t index = 0;
    std::size_t error_count = 0;
    std::string message;
    std::exception_ptr first_exception{};
};

struct Metrics {
    std::size_t input_records = 0;
    std::size_t blocks = 0;
    unsigned worker_threads = 0;
    double classify_seconds = 0.0;
    double scatter_seconds = 0.0;
    double total_seconds = 0.0;
    std::size_t bitmap_bytes = 0;
    std::size_t block_metadata_bytes = 0;
    std::size_t prefix_bytes = 0;
    std::size_t temporary_record_bytes = 0;
    std::size_t auxiliary_bytes = 0;
    std::size_t record_storage_bytes = 0;
    double auxiliary_ratio = 0.0;
    double working_memory_ratio = 0.0;
};

struct Report {
    Status status = Status::Ok;
    std::size_t true_count = 0;
    std::size_t false_count = 0;
    std::optional<ErrorInfo> error;
    Metrics metrics;

    bool ok() const noexcept {
        return status == Status::Ok;
    }
};

class PartitionPredicateError : public std::runtime_error {
public:
    PartitionPredicateError(std::size_t index, std::string message)
        : std::runtime_error(std::move(message)), index_(index) {}

    std::size_t index() const noexcept {
        return index_;
    }

private:
    std::size_t index_;
};

namespace detail {

using Clock = std::chrono::steady_clock;

inline double elapsed_seconds(Clock::time_point start, Clock::time_point finish) {
    return std::chrono::duration<double>(finish - start).count();
}

inline std::size_t align_block_size(std::size_t block_records) {
    constexpr std::size_t alignment = 64;
    const std::size_t requested = block_records == 0 ? kDefaultBlockRecords : block_records;
    return std::max<std::size_t>(alignment,
                                 ((requested + alignment - 1) / alignment) * alignment);
}

inline unsigned resolve_threads(unsigned requested, std::size_t blocks) {
    if (blocks <= 1) {
        return 1;
    }
    unsigned hardware = std::thread::hardware_concurrency();
    if (hardware == 0) {
        hardware = 4;
    }
    unsigned wanted = requested == 0 ? std::min(hardware, kDefaultMaxThreads) : requested;
    wanted = std::max<unsigned>(1, wanted);
    return std::min(wanted, static_cast<unsigned>(blocks));
}

template <class BlockFunction>
void run_blocks(std::size_t block_count, unsigned thread_count, BlockFunction&& run_block) {
    if (block_count == 0) {
        return;
    }
    if (thread_count <= 1) {
        for (std::size_t block = 0; block < block_count; ++block) {
            run_block(block);
        }
        return;
    }

    std::atomic<std::size_t> next_block{0};
    std::vector<std::thread> workers;
    workers.reserve(thread_count - 1);

    for (unsigned worker = 1; worker < thread_count; ++worker) {
        workers.emplace_back([&]() {
            while (true) {
                const std::size_t block = next_block.fetch_add(1, std::memory_order_relaxed);
                if (block >= block_count) {
                    break;
                }
                run_block(block);
            }
        });
    }

    while (true) {
        const std::size_t block = next_block.fetch_add(1, std::memory_order_relaxed);
        if (block >= block_count) {
            break;
        }
        run_block(block);
    }

    for (std::thread& worker : workers) {
        worker.join();
    }
}

class BlockThreadPool {
public:
    explicit BlockThreadPool(unsigned worker_count) {
        workers_.reserve(worker_count);
        for (unsigned worker = 0; worker < worker_count; ++worker) {
            workers_.emplace_back([this]() { worker_loop(); });
        }
    }

    ~BlockThreadPool() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            shutdown_ = true;
        }
        condition_.notify_all();
        for (std::thread& worker : workers_) {
            if (worker.joinable()) {
                worker.join();
            }
        }
    }

    BlockThreadPool(const BlockThreadPool&) = delete;
    BlockThreadPool& operator=(const BlockThreadPool&) = delete;

    template <class BlockFunction>
    void run(std::size_t block_count, BlockFunction&& run_block) {
        if (block_count == 0) {
            return;
        }
        {
            std::lock_guard<std::mutex> lock(mutex_);
            task_ = std::function<void(std::size_t)>(std::forward<BlockFunction>(run_block));
            block_count_ = block_count;
            next_block_.store(0, std::memory_order_relaxed);
            finished_workers_ = 0;
            ++generation_;
        }
        condition_.notify_all();

        std::unique_lock<std::mutex> done_lock(mutex_);
        done_condition_.wait(done_lock, [this]() {
            return finished_workers_ == workers_.size();
        });
    }

private:
    void worker_loop() {
        std::uint64_t seen_generation = 0;
        while (true) {
            std::function<void(std::size_t)> task;
            std::size_t block_count = 0;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                condition_.wait(lock, [&]() {
                    return shutdown_ || generation_ != seen_generation;
                });
                if (shutdown_) {
                    return;
                }
                seen_generation = generation_;
                task = task_;
                block_count = block_count_;
            }

            while (true) {
                const std::size_t block =
                    next_block_.fetch_add(1, std::memory_order_relaxed);
                if (block >= block_count) {
                    break;
                }
                task(block);
            }

            {
                std::lock_guard<std::mutex> lock(mutex_);
                ++finished_workers_;
                if (finished_workers_ == workers_.size()) {
                    done_condition_.notify_all();
                }
            }
        }
    }

    std::vector<std::thread> workers_;
    std::mutex mutex_;
    std::condition_variable condition_;
    std::condition_variable done_condition_;
    std::function<void(std::size_t)> task_;
    std::atomic<std::size_t> next_block_{0};
    std::size_t block_count_ = 0;
    unsigned finished_workers_ = 0;
    std::uint64_t generation_ = 0;
    bool shutdown_ = false;
};

struct BlockInfo {
    std::size_t true_count = 0;
    bool has_error = false;
    ErrorInfo error;
};

inline ErrorInfo make_error_info(std::size_t index, const std::exception& exception) {
    ErrorInfo info;
    info.index = index;
    info.error_count = 1;
    info.message = exception.what();
    info.first_exception = std::current_exception();
    return info;
}

inline ErrorInfo make_error_info(std::size_t index) {
    ErrorInfo info;
    info.index = index;
    info.error_count = 1;
    info.message = "unknown predicate exception";
    info.first_exception = std::current_exception();
    return info;
}

template <class T>
constexpr bool can_stream_copy() {
#if defined(__x86_64__) || defined(_M_X64)
    return std::is_trivially_copyable_v<T> && (sizeof(T) % sizeof(long long) == 0);
#else
    return false;
#endif
}

template <class T>
inline void stream_copy_record(T& destination, const T& source) {
    const unsigned char* source_bytes = reinterpret_cast<const unsigned char*>(&source);
    unsigned char* destination_bytes = reinterpret_cast<unsigned char*>(&destination);
    for (std::size_t offset = 0; offset < sizeof(T); offset += sizeof(long long)) {
        long long chunk = 0;
        std::memcpy(&chunk, source_bytes + offset, sizeof(chunk));
#if defined(__x86_64__) || defined(_M_X64)
        _mm_stream_si64(reinterpret_cast<long long*>(destination_bytes + offset), chunk);
#endif
    }
}

inline void stream_store_fence() {
#if defined(__x86_64__) || defined(_M_X64)
    _mm_sfence();
#endif
}

}  // namespace detail

template <class T>
class StablePartitionKernel {
public:
    explicit StablePartitionKernel(Options options = {}) : options_(options) {}

    const Options& options() const noexcept {
        return options_;
    }

    template <class Predicate>
    Report partition(std::vector<T>& records, Predicate predicate) {
    Report report;
    const std::size_t n = records.size();
    report.metrics.input_records = n;
    report.metrics.record_storage_bytes = n * sizeof(T);

    if (n == 0) {
        return report;
    }

    const std::size_t block_size = detail::align_block_size(options_.block_records);
    const std::size_t block_count = (n + block_size - 1) / block_size;
    const unsigned thread_count = detail::resolve_threads(options_.threads, block_count);

    report.metrics.blocks = block_count;
    report.metrics.worker_threads = thread_count;

    const auto total_start = detail::Clock::now();
    const auto classify_start = detail::Clock::now();

    true_bits_.assign((n + 63) / 64, 0);
    block_infos_.assign(block_count, detail::BlockInfo{});

    auto classify_block = [&](std::size_t block) {
        const std::size_t begin = block * block_size;
        const std::size_t end = std::min(n, begin + block_size);
        detail::BlockInfo& info = block_infos_[block];

        for (std::size_t index = begin; index < end; ++index) {
            try {
                const bool matches = static_cast<bool>(predicate(records[index]));
                if (matches) {
                    true_bits_[index >> 6] |= std::uint64_t{1} << (index & 63U);
                    ++info.true_count;
                }
            } catch (const std::exception& exception) {
                if (!info.has_error) {
                    info.has_error = true;
                    info.error = detail::make_error_info(index, exception);
                }
                break;
            } catch (...) {
                if (!info.has_error) {
                    info.has_error = true;
                    info.error = detail::make_error_info(index);
                }
                break;
            }
        }
    };

    if (thread_count <= 1) {
        detail::run_blocks(block_count, 1, classify_block);
    } else {
        if (!executor_) {
            unsigned pool_workers = options_.threads;
            if (pool_workers == 0) {
                const unsigned hardware = std::thread::hardware_concurrency();
                pool_workers = hardware == 0 ? 4 : std::min(hardware, kDefaultMaxThreads);
            }
            executor_ = std::make_unique<detail::BlockThreadPool>(pool_workers);
        }
        executor_->run(block_count, classify_block);
    }

    const auto classify_end = detail::Clock::now();
    report.metrics.classify_seconds = detail::elapsed_seconds(classify_start, classify_end);
    report.metrics.bitmap_bytes = true_bits_.capacity() * sizeof(std::uint64_t);
    report.metrics.block_metadata_bytes =
        block_infos_.capacity() * sizeof(detail::BlockInfo);

    std::size_t true_total = 0;
    std::size_t error_total = 0;
    std::optional<ErrorInfo> first_error;

    for (const detail::BlockInfo& info : block_infos_) {
        true_total += info.true_count;
        if (info.has_error) {
            ++error_total;
            if (!first_error || info.error.index < first_error->index) {
                first_error = info.error;
            }
        }
    }

    if (first_error) {
        first_error->error_count = error_total;
        report.status = Status::PredicateError;
        report.error = std::move(first_error);
        report.metrics.prefix_bytes = 0;
        report.metrics.temporary_record_bytes = 0;
        report.metrics.auxiliary_bytes =
            report.metrics.bitmap_bytes + report.metrics.block_metadata_bytes;
        report.metrics.auxiliary_ratio =
            static_cast<double>(report.metrics.auxiliary_bytes) /
            static_cast<double>(report.metrics.record_storage_bytes);
        report.metrics.working_memory_ratio = report.metrics.auxiliary_ratio;
        report.metrics.total_seconds =
            detail::elapsed_seconds(total_start, detail::Clock::now());
        return report;
    }

    true_prefix_.assign(block_count + 1, 0);
    false_prefix_.assign(block_count + 1, 0);
    for (std::size_t block = 0; block < block_count; ++block) {
        const std::size_t begin = block * block_size;
        const std::size_t end = std::min(n, begin + block_size);
        const std::size_t false_count = (end - begin) - block_infos_[block].true_count;
        true_prefix_[block + 1] = true_prefix_[block] + block_infos_[block].true_count;
        false_prefix_[block + 1] = false_prefix_[block] + false_count;
    }

    report.metrics.prefix_bytes =
        true_prefix_.capacity() * sizeof(std::size_t) +
        false_prefix_.capacity() * sizeof(std::size_t);

    const auto scatter_start = detail::Clock::now();
    scratch_.resize(n);
    constexpr bool stream_records = detail::can_stream_copy<T>();

    auto scatter_block = [&](std::size_t block) {
        const std::size_t begin = block * block_size;
        const std::size_t end = std::min(n, begin + block_size);
        std::size_t true_cursor = true_prefix_[block];
        std::size_t false_cursor = true_total + false_prefix_[block];

        for (std::size_t index = begin; index < end; ++index) {
            const bool matches =
                (true_bits_[index >> 6] >> (index & 63U)) & std::uint64_t{1};
            T& destination = matches ? scratch_[true_cursor] : scratch_[false_cursor];
            if constexpr (stream_records) {
                detail::stream_copy_record(destination, records[index]);
            } else {
                destination = std::move(records[index]);
            }
            if (matches) {
                ++true_cursor;
            } else {
                ++false_cursor;
            }
        }
        if constexpr (stream_records) {
            detail::stream_store_fence();
        }
    };

    if (thread_count <= 1) {
        detail::run_blocks(block_count, 1, scatter_block);
    } else {
        executor_->run(block_count, scatter_block);
    }
    const auto scatter_end = detail::Clock::now();

    report.metrics.temporary_record_bytes = scratch_.capacity() * sizeof(T);
    records.swap(scratch_);

    report.true_count = true_total;
    report.false_count = n - true_total;
    report.metrics.scatter_seconds = detail::elapsed_seconds(scatter_start, scatter_end);
    report.metrics.auxiliary_bytes =
        report.metrics.bitmap_bytes +
        report.metrics.block_metadata_bytes +
        report.metrics.prefix_bytes +
        report.metrics.temporary_record_bytes;
    report.metrics.auxiliary_ratio =
        static_cast<double>(report.metrics.auxiliary_bytes) /
        static_cast<double>(report.metrics.record_storage_bytes);
    report.metrics.working_memory_ratio =
        static_cast<double>(report.metrics.bitmap_bytes +
                           report.metrics.block_metadata_bytes +
                           report.metrics.prefix_bytes) /
        static_cast<double>(report.metrics.record_storage_bytes);
    report.metrics.total_seconds = detail::elapsed_seconds(total_start, scatter_end);
    return report;
    }

private:
    Options options_;
    std::vector<std::uint64_t> true_bits_;
    std::vector<detail::BlockInfo> block_infos_;
    std::vector<std::size_t> true_prefix_;
    std::vector<std::size_t> false_prefix_;
    std::vector<T> scratch_;
    std::unique_ptr<detail::BlockThreadPool> executor_;
};

template <class T, class Predicate>
Report stable_partition_parallel(std::vector<T>& records,
                                 Predicate predicate,
                                 Options options = {}) {
    StablePartitionKernel<T> kernel(options);
    return kernel.partition(records, std::move(predicate));
}

template <class T, class Predicate>
void stable_partition_strict(std::vector<T>& records,
                             Predicate predicate,
                             Options options = {}) {
    Report report = stable_partition_parallel(records, std::move(predicate), options);
    if (report.status == Status::PredicateError && report.error) {
        throw PartitionPredicateError(report.error->index, report.error->message);
    }
}

}  // namespace stable_partition

#endif
