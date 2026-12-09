#ifndef SEGMENTED_SCAN_SEGMENTED_SCAN_HPP
#define SEGMENTED_SCAN_SEGMENTED_SCAN_HPP

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <functional>
#include <future>
#include <limits>
#include <memory>
#include <mutex>
#include <queue>
#include <stdexcept>
#include <string>
#include <thread>
#include <type_traits>
#include <vector>

#if defined(_OPENMP)
#include <omp.h>
#endif

#if defined(__x86_64__) && defined(__AVX2__)
#include <immintrin.h>
#define SEGMENTED_SCAN_HAS_AVX2 1
#endif

namespace segmented_scan {

namespace detail {

class ThreadPool {
public:
    explicit ThreadPool(unsigned thread_count) {
        const unsigned count = thread_count == 0 ? 1u : thread_count;
        workers_.reserve(count);
        for (unsigned index = 0; index < count; ++index) {
            workers_.emplace_back([this]() { worker_loop(); });
        }
    }

    ~ThreadPool() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            stopping_ = true;
        }
        condition_.notify_all();
        for (std::thread& worker : workers_) {
            worker.join();
        }
    }

    ThreadPool(const ThreadPool&) = delete;
    ThreadPool& operator=(const ThreadPool&) = delete;

    template <class Task>
    std::future<void> submit(Task&& task) {
        auto packaged = std::make_shared<std::packaged_task<void()>>(
            std::forward<Task>(task));
        std::future<void> future = packaged->get_future();
        {
            std::lock_guard<std::mutex> lock(mutex_);
            tasks_.emplace([packaged]() { (*packaged)(); });
        }
        condition_.notify_one();
        return future;
    }

private:
    void worker_loop() {
        for (;;) {
            std::function<void()> task;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                condition_.wait(lock, [this]() {
                    return stopping_ || !tasks_.empty();
                });
                if (stopping_ && tasks_.empty()) {
                    return;
                }
                task = std::move(tasks_.front());
                tasks_.pop();
            }
            task();
        }
    }

    std::vector<std::thread> workers_;
    std::queue<std::function<void()>> tasks_;
    std::mutex mutex_;
    std::condition_variable condition_;
    bool stopping_ = false;
};

inline ThreadPool& global_thread_pool() {
    unsigned hardware = std::thread::hardware_concurrency();
    if (hardware == 0) {
        hardware = 1;
    }
    static ThreadPool pool(hardware);
    return pool;
}

}  // namespace detail

class ScanError : public std::invalid_argument {
public:
    explicit ScanError(const std::string& message)
        : std::invalid_argument(message) {}
};

struct SegmentRange {
    std::size_t begin;
    std::size_t end;
};

struct ScanOptions {
    unsigned thread_count = 0;
    bool parallel = true;
};

struct ScanReport {
    std::size_t element_count = 0;
    std::size_t segment_count = 0;
    std::size_t empty_segment_count = 0;
    unsigned threads_used = 1;
    std::size_t explicit_workspace_bytes = 0;
};

namespace detail {

template <class Type>
struct IsScanValueType
    : std::disjunction<
          std::is_same<Type, float>,
          std::is_same<Type, double>,
          std::is_same<Type, long double>,
          std::is_same<Type, signed char>,
          std::is_same<Type, unsigned char>,
          std::is_same<Type, short>,
          std::is_same<Type, unsigned short>,
          std::is_same<Type, int>,
          std::is_same<Type, unsigned int>,
          std::is_same<Type, long>,
          std::is_same<Type, unsigned long>,
          std::is_same<Type, long long>,
          std::is_same<Type, unsigned long long>,
          std::is_same<Type, int8_t>,
          std::is_same<Type, uint8_t>,
          std::is_same<Type, int16_t>,
          std::is_same<Type, uint16_t>,
          std::is_same<Type, int32_t>,
          std::is_same<Type, uint32_t>,
          std::is_same<Type, int64_t>,
          std::is_same<Type, uint64_t>> {};

template <class Accumulator, class Value>
inline Accumulator forward_add(Accumulator accumulator, Value value) noexcept {
    if constexpr (std::is_floating_point_v<Accumulator>) {
        return accumulator + static_cast<Accumulator>(value);
    } else {
        using UnsignedAccumulator = std::make_unsigned_t<Accumulator>;
        UnsignedAccumulator left =
            static_cast<UnsignedAccumulator>(accumulator);
        UnsignedAccumulator right =
            static_cast<UnsignedAccumulator>(static_cast<Accumulator>(value));
        UnsignedAccumulator wrapped =
            static_cast<UnsignedAccumulator>(left + right);
        Accumulator result;
        std::memcpy(&result, &wrapped, sizeof(result));
        return result;
    }
}

template <class Type>
inline bool bitwise_equal(const Type& left, const Type& right) noexcept {
    return std::memcmp(&left, &right, sizeof(Type)) == 0;
}

inline std::size_t validate_layout(const void* input,
                                  const void* output,
                                  const std::size_t* offsets,
                                  std::size_t element_count,
                                  std::size_t offset_count) {
    if (offsets == nullptr) {
        throw ScanError("segmented scan requires non-null input, output and offsets");
    }
    if (element_count != 0 && (input == nullptr || output == nullptr)) {
        throw ScanError("segmented scan requires non-null input and output for non-empty arrays");
    }
    if (offset_count < 2) {
        throw ScanError("offsets must contain one endpoint per segment plus the final endpoint");
    }
    if (offsets[0] != 0) {
        throw ScanError("the first offset must be zero for a concatenated segment layout");
    }
    if (offsets[offset_count - 1] != element_count) {
        throw ScanError("the final offset must equal the input element count");
    }

    const std::size_t segment_count = offset_count - 1;
    for (std::size_t index = 0; index < offset_count; ++index) {
        if (offsets[index] > element_count) {
            throw ScanError("an offset lies outside the input array");
        }
        if (index > 0 && offsets[index] < offsets[index - 1]) {
            throw ScanError("segment offsets must be non-decreasing");
        }
    }
    return segment_count;
}

template <class InputType, class Accumulator>
inline void scan_one_segment_forward(const InputType* input,
                                     Accumulator* output,
                                     std::size_t count) noexcept {
    Accumulator carry{};
    for (std::size_t index = 0; index < count; ++index) {
        carry = forward_add<Accumulator>(carry, input[index]);
        output[index] = carry;
    }
}

template <class InputType, class Accumulator>
inline void scan_two_segments_interleaved(const InputType* input,
                                         Accumulator* output,
                                         const std::size_t* offsets,
                                         std::size_t first_segment,
                                         std::size_t second_segment) {
    const std::size_t first_begin = offsets[first_segment];
    const std::size_t first_end = offsets[first_segment + 1];
    const std::size_t second_begin = offsets[second_segment];
    const std::size_t second_end = offsets[second_segment + 1];
    const std::size_t first_length = first_end - first_begin;
    const std::size_t second_length = second_end - second_begin;

    const InputType* first_input = input + first_begin;
    const InputType* second_input = input + second_begin;
    Accumulator* first_output = output + first_begin;
    Accumulator* second_output = output + second_begin;

    Accumulator first_carry{};
    Accumulator second_carry{};
    const std::size_t common_length = std::min(first_length, second_length);

    for (std::size_t index = 0; index < common_length; ++index) {
        first_carry = forward_add<Accumulator>(first_carry, first_input[index]);
        first_output[index] = first_carry;
        second_carry = forward_add<Accumulator>(second_carry, second_input[index]);
        second_output[index] = second_carry;
    }
    for (std::size_t index = common_length; index < first_length; ++index) {
        first_carry = forward_add<Accumulator>(first_carry, first_input[index]);
        first_output[index] = first_carry;
    }
    for (std::size_t index = common_length; index < second_length; ++index) {
        second_carry = forward_add<Accumulator>(second_carry, second_input[index]);
        second_output[index] = second_carry;
    }
}

template <class InputType, class Accumulator, unsigned GroupWidth>
inline void scan_segment_group_interleaved(const InputType* input,
                                           Accumulator* output,
                                           const std::size_t* offsets,
                                           std::size_t first_segment,
                                           unsigned active_count) {
    if (active_count == 0) {
        return;
    }

    const InputType* inputs[GroupWidth];
    Accumulator* outputs[GroupWidth];
    std::size_t lengths[GroupWidth];
    Accumulator carries[GroupWidth]{};
    std::size_t common_length = std::numeric_limits<std::size_t>::max();

#if defined(SEGMENTED_SCAN_HAS_AVX2)
    if constexpr (std::is_same_v<Accumulator, double> && GroupWidth == 4) {
        if (active_count == 4) {
            const double* lanes_input[4];
            double* lanes_output[4];
            std::size_t lanes_length[4];
            std::size_t avx_common = std::numeric_limits<std::size_t>::max();
            for (unsigned lane = 0; lane < 4; ++lane) {
                const std::size_t segment = first_segment + lane;
                const std::size_t begin = offsets[segment];
                const std::size_t end = offsets[segment + 1];
                lanes_input[lane] = input + begin;
                lanes_output[lane] = output + begin;
                lanes_length[lane] = end - begin;
                avx_common = std::min(avx_common, lanes_length[lane]);
            }
            __m256d carries = _mm256_setzero_pd();
            for (std::size_t index = 0; index < avx_common; ++index) {
                const __m256d values = _mm256_setr_pd(
                    lanes_input[0][index], lanes_input[1][index],
                    lanes_input[2][index], lanes_input[3][index]);
                carries = _mm256_add_pd(carries, values);
                const __m128d low = _mm256_castpd256_pd128(carries);
                const __m128d high = _mm256_extractf128_pd(carries, 1);
                _mm_store_sd(lanes_output[0] + index, low);
                _mm_store_sd(lanes_output[1] + index,
                             _mm_unpackhi_pd(low, low));
                _mm_store_sd(lanes_output[2] + index, high);
                _mm_store_sd(lanes_output[3] + index,
                             _mm_unpackhi_pd(high, high));
            }
            const __m128d final_low = _mm256_castpd256_pd128(carries);
            const __m128d final_high = _mm256_extractf128_pd(carries, 1);
            const double lane_carries[4] = {
                _mm_cvtsd_f64(final_low),
                _mm_cvtsd_f64(_mm_unpackhi_pd(final_low, final_low)),
                _mm_cvtsd_f64(final_high),
                _mm_cvtsd_f64(_mm_unpackhi_pd(final_high, final_high))};
            for (unsigned lane = 0; lane < 4; ++lane) {
                double carry = lane_carries[lane];
                for (std::size_t index = avx_common;
                     index < lanes_length[lane]; ++index) {
                    carry = forward_add<double>(carry, lanes_input[lane][index]);
                    lanes_output[lane][index] = carry;
                }
            }
            return;
        }
    }
#endif

    for (unsigned lane = 0; lane < active_count; ++lane) {
        const std::size_t segment = first_segment + lane;
        const std::size_t begin = offsets[segment];
        const std::size_t end = offsets[segment + 1];
        inputs[lane] = input + begin;
        outputs[lane] = output + begin;
        lengths[lane] = end - begin;
        common_length = std::min(common_length, lengths[lane]);
    }

    for (std::size_t index = 0; index < common_length; ++index) {
        for (unsigned lane = 0; lane < active_count; ++lane) {
            carries[lane] =
                forward_add<Accumulator>(carries[lane], inputs[lane][index]);
            outputs[lane][index] = carries[lane];
        }
    }
    for (unsigned lane = 0; lane < active_count; ++lane) {
        for (std::size_t index = common_length; index < lengths[lane]; ++index) {
            carries[lane] =
                forward_add<Accumulator>(carries[lane], inputs[lane][index]);
            outputs[lane][index] = carries[lane];
        }
    }
}

}  // namespace detail

template <class InputType, class Accumulator = InputType>
ScanReport scan_segments_reference(const InputType* input,
                                   Accumulator* output,
                                   std::size_t element_count,
                                   const std::size_t* offsets,
                                   std::size_t offset_count) {
    static_assert(detail::IsScanValueType<InputType>::value,
                  "InputType must be a supported integer or floating-point type");
    static_assert(std::is_arithmetic_v<Accumulator>,
                  "Accumulator must be an arithmetic type");
    static_assert(!std::is_floating_point_v<InputType> ||
                      std::is_floating_point_v<Accumulator>,
                  "floating-point inputs require a floating-point accumulator");

    const std::size_t segment_count = detail::validate_layout(
        input, output, offsets, element_count, offset_count);

    ScanReport report;
    report.element_count = element_count;
    report.segment_count = segment_count;
    report.threads_used = 1;

    for (std::size_t segment = 0; segment < segment_count; ++segment) {
        const std::size_t begin = offsets[segment];
        const std::size_t end = offsets[segment + 1];
        if (begin == end) {
            ++report.empty_segment_count;
            continue;
        }
        detail::scan_one_segment_forward<InputType, Accumulator>(
            input + begin, output + begin, end - begin);
    }
    return report;
}

template <class InputType, class Accumulator = InputType>
ScanReport scan_segments(const InputType* input,
                         Accumulator* output,
                         std::size_t element_count,
                         const std::size_t* offsets,
                         std::size_t offset_count,
                         ScanOptions options = {}) {
    static_assert(detail::IsScanValueType<InputType>::value,
                  "InputType must be a supported integer or floating-point type");
    static_assert(std::is_arithmetic_v<Accumulator>,
                  "Accumulator must be an arithmetic type");
    static_assert(!std::is_floating_point_v<InputType> ||
                      std::is_floating_point_v<Accumulator>,
                  "floating-point inputs require a floating-point accumulator");

    const std::size_t segment_count = detail::validate_layout(
        input, output, offsets, element_count, offset_count);

    ScanReport report;
    report.element_count = element_count;
    report.segment_count = segment_count;
    for (std::size_t segment = 0; segment < segment_count; ++segment) {
        if (offsets[segment] == offsets[segment + 1]) {
            ++report.empty_segment_count;
        }
    }

    unsigned hardware_threads = std::thread::hardware_concurrency();
    if (hardware_threads == 0) {
        hardware_threads = 1;
    }
    unsigned requested_threads =
        options.thread_count == 0 ? hardware_threads : options.thread_count;
    unsigned worker_count = std::min(requested_threads, hardware_threads);
    worker_count = std::min<unsigned>(worker_count, static_cast<unsigned>(segment_count));

    if (!options.parallel || worker_count <= 1) {
        return scan_segments_reference<InputType, Accumulator>(
            input, output, element_count, offsets, offset_count);
    }

#if defined(_OPENMP)
    {
        constexpr unsigned group_width = 4;
        const std::size_t group_count =
            (segment_count + group_width - 1) / group_width;
        const int openmp_threads = static_cast<int>(worker_count);
#pragma omp parallel for schedule(dynamic, 1) num_threads(openmp_threads)
        for (long long group_index = 0;
             group_index < static_cast<long long>(group_count);
             ++group_index) {
            const std::size_t first_segment =
                static_cast<std::size_t>(group_index) * group_width;
            const unsigned active_count = static_cast<unsigned>(std::min(
                static_cast<std::size_t>(group_width),
                segment_count - first_segment));
            detail::scan_segment_group_interleaved<InputType, Accumulator,
                                                   group_width>(
                input, output, offsets, first_segment, active_count);
        }
        report.threads_used = worker_count;
        report.explicit_workspace_bytes = 0;
        return report;
    }
#endif

    detail::ThreadPool& pool = detail::global_thread_pool();
    std::atomic<std::size_t> next_segment{0};
    std::vector<std::future<void>> futures;
    futures.reserve(worker_count);

    auto run_worker = [&]() {
        while (true) {
            const std::size_t segment =
                next_segment.fetch_add(1, std::memory_order_relaxed);
            if (segment >= segment_count) {
                break;
            }
            const std::size_t begin = offsets[segment];
            const std::size_t end = offsets[segment + 1];
            if (begin != end) {
                detail::scan_one_segment_forward<InputType, Accumulator>(
                    input + begin, output + begin, end - begin);
            }
        }
    };

    for (unsigned worker_id = 0; worker_id < worker_count; ++worker_id) {
        futures.push_back(pool.submit([&]() { run_worker(); }));
    }
    for (std::future<void>& future : futures) {
        future.get();
    }

    report.threads_used = worker_count;
    report.explicit_workspace_bytes =
        futures.capacity() * sizeof(std::future<void>);
    return report;
}

template <class Type>
std::vector<Type> segmented_cumulative_scan(const std::vector<Type>& values,
                                            const std::vector<std::size_t>& segment_lengths,
                                            ScanOptions options = {}) {
    if (segment_lengths.empty()) {
        throw ScanError("segment_lengths must contain at least one segment");
    }

    std::vector<std::size_t> offsets(segment_lengths.size() + 1, 0);
    std::size_t total = 0;
    for (std::size_t index = 0; index < segment_lengths.size(); ++index) {
        const std::size_t length = segment_lengths[index];
        if (length > std::numeric_limits<std::size_t>::max() - total) {
            throw ScanError("segment lengths overflow the flat array size");
        }
        total += length;
        offsets[index + 1] = total;
    }
    if (total != values.size()) {
        throw ScanError("sum of segment lengths must equal the input vector size");
    }

    std::vector<Type> result(values.size());
    scan_segments<Type, Type>(values.data(), result.data(), values.size(),
                               offsets.data(), offsets.size(), options);
    return result;
}

template <class Type>
std::vector<Type> segmented_prefix_scan(const std::vector<Type>& values,
                                       const std::vector<std::size_t>& segment_lengths,
                                       ScanOptions options = {}) {
    return segmented_cumulative_scan(values, segment_lengths, options);
}

class SegmentedScanRunner {
public:
    explicit SegmentedScanRunner(ScanOptions options = {}) : options_(options) {}

    template <class InputType, class Accumulator = InputType>
    ScanReport run(const InputType* input,
                   Accumulator* output,
                   std::size_t element_count,
                   const std::size_t* offsets,
                   std::size_t offset_count) const {
        return scan_segments<InputType, Accumulator>(
            input, output, element_count, offsets, offset_count, options_);
    }

    template <class Type>
    std::vector<Type> run(const std::vector<Type>& values,
                         const std::vector<std::size_t>& segment_lengths) const {
        return segmented_cumulative_scan(values, segment_lengths, options_);
    }

    void reset() noexcept {}

    const ScanOptions& options() const noexcept { return options_; }

private:
    ScanOptions options_;
};

}  // namespace segmented_scan

#endif
