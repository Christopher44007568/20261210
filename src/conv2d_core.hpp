// conv2d_core.hpp - header-only optimized direct 2D convolution engine.
//
// Design notes:
//  * Every output row (n, k, oy) is one independent work item; the row is
//    vectorized across output columns with double-precision accumulators.
//  * For stride_w == 1 the interior block uses contiguous loads and a
//    proven in-bounds condition (no bounds checks in the hot loop); left/
//    right edge columns and the vector tail use the exact scalar path.
//  * For stride_w != 1 each vector lane computes its own coordinate with an
//    explicit bounds test, so strided/dilated/padded cases stay exact.
//  * No heap allocation happens on the hot path; the only shared runtime
//    state is a persistent worker thread pool (disjoint output rows).
#ifndef CONV2D_CORE_HPP
#define CONV2D_CORE_HPP

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <mutex>
#include <type_traits>
#include <thread>
#include <vector>

#if defined(__x86_64__) || defined(_M_X64)
#include <immintrin.h>
#define CONV2D_X86 1
#endif

namespace conv2d {

struct Params {
    int N = 0;
    int C = 1;
    int K = 1;
    int H = 1;
    int W = 1;
    int KH = 1;
    int KW = 1;
    int SH = 1;
    int SW = 1;
    int DH = 1;
    int DW = 1;
    int PT = 0;
    int PB = 0;
    int PL = 0;
    int PR = 0;
    bool has_bias = false;
    int threads = 0;
};

enum class Status { Ok = 0, InvalidArg = 1 };

// Floor division a/b for b > 0 (C++ truncates toward zero).
inline int floor_div_floor(int a, int b) {
    int q = a / b;
    int r = a % b;
    if (r != 0 && ((r < 0) != (b < 0))) --q;
    return q;
}

inline int output_height(const Params& p) {
    int v = floor_div_floor(p.H + p.PT + p.PB - p.DH * (p.KH - 1) - 1,
                            p.SH) + 1;
    return v > 0 ? v : 0;
}

inline int output_width(const Params& p) {
    int v = floor_div_floor(p.W + p.PL + p.PR - p.DW * (p.KW - 1) - 1,
                            p.SW) + 1;
    return v > 0 ? v : 0;
}

inline bool params_valid(const Params& p) {
    if (p.N < 0) return false;
    if (p.C < 1 || p.K < 1 || p.H < 1 || p.W < 1) return false;
    if (p.KH < 1 || p.KW < 1) return false;
    if (p.SH < 1 || p.SW < 1 || p.DH < 1 || p.DW < 1) return false;
    if (p.PT < 0 || p.PB < 0 || p.PL < 0 || p.PR < 0) return false;
    if (p.threads < 0) return false;
    return true;
}

// Number of physical cores, best-effort (sysfs topology, then logical count).
inline int physical_cores() {
    static const int cached = []() -> int {
        long logical = std::thread::hardware_concurrency();
        if (logical < 1) logical = 1;
        int siblings = 1;
        FILE* f = std::fopen(
            "/sys/devices/system/cpu/cpu0/topology/thread_siblings_list", "r");
        if (f) {
            char buf[256];
            if (std::fgets(buf, sizeof(buf), f)) {
                int count = 0;
                char* tok = std::strtok(buf, ",-\n");
                while (tok) {
                    ++count;
                    tok = std::strtok(nullptr, ",-\n");
                }
                if (count > 0) siblings = count;
            }
            std::fclose(f);
        }
        int phys = static_cast<int>(logical) / siblings;
        return phys >= 1 ? phys : static_cast<int>(logical);
    }();
    return cached;
}

inline int resolve_threads(int requested) {
    int t = requested;
    if (t <= 0) {
        const char* env = std::getenv("CONV2D_THREADS");
        if (env != nullptr && *env != '\0') t = std::atoi(env);
    }
    if (t <= 0) t = physical_cores();
    if (t < 1) t = 1;
    return t;
}

// Persistent parallel-for pool. The caller also participates and run() blocks
// until every item is processed. Jobs carry a monotonic epoch; each worker
// remembers the epoch it last observed, and the wait predicate compares the
// current epoch against that value while holding the mutex, so a worker that
// reaches its wait after a job was posted cannot lose the wakeup. A dispatch
// mutex serializes concurrent callers.
class ThreadPool {
public:
    static ThreadPool& instance() {
        static ThreadPool pool(physical_cores() > 0 ? physical_cores() : 1);
        return pool;
    }

    explicit ThreadPool(int worker_count) : workers_(worker_count) {
        for (int id = 0; id < workers_; ++id) {
            threads_.emplace_back([this, id] { worker_loop(id); });
        }
    }

    ~ThreadPool() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            shutdown_ = true;
        }
        wake_cv_.notify_all();
        for (auto& thread : threads_) {
            if (thread.joinable()) thread.join();
        }
    }

    ThreadPool(const ThreadPool&) = delete;
    ThreadPool& operator=(const ThreadPool&) = delete;

    template <class F>
    void run(size_t count, int total_threads, F&& fn) {
        if (count == 0) return;
        std::lock_guard<std::mutex> dispatch_lock(dispatch_mutex_);

        int worker_participants = 0;
        if (total_threads > 1) {
            worker_participants = std::min(total_threads - 1, workers_);
        }
        if (worker_participants <= 0) {
            for (size_t i = 0; i < count; ++i) fn(i);
            return;
        }

        std::function<void(size_t)> job = [&fn](size_t i) { fn(i); };
        {
            std::unique_lock<std::mutex> lock(mutex_);
            job_ = job;
            next_index_.store(0, std::memory_order_relaxed);
            item_count_ = count;
            participating_ = worker_participants;
            finished_ = worker_participants;
            ++generation_;
        }
        wake_cv_.notify_all();

        // The calling thread is the (extra) participant.
        size_t index;
        while ((index = next_index_.fetch_add(1,
                                              std::memory_order_acq_rel)) < count) {
            fn(index);
        }

        std::unique_lock<std::mutex> lock(mutex_);
        done_cv_.wait(lock, [this] { return finished_ == 0; });
        job_ = nullptr;
    }

private:
    void worker_loop(int id) {
        uint64_t seen_generation = 0;
        for (;;) {
            std::unique_lock<std::mutex> lock(mutex_);
            wake_cv_.wait(lock, [&] {
                return shutdown_ || generation_ != seen_generation;
            });
            if (shutdown_) return;

            const uint64_t job_generation = generation_;
            bool participates = id < participating_;
            std::function<void(size_t)> job = job_;
            size_t count = item_count_;
            lock.unlock();

            if (participates && job) {
                size_t index;
                while ((index = next_index_.fetch_add(
                            1, std::memory_order_acq_rel)) < count) {
                    job(index);
                }
                std::lock_guard<std::mutex> done_lock(mutex_);
                if (--finished_ == 0) {
                    done_cv_.notify_all();
                }
            }
            std::lock_guard<std::mutex> seen_lock(mutex_);
            seen_generation = job_generation;
        }
    }

    int workers_;
    std::vector<std::thread> threads_;
    std::mutex dispatch_mutex_;
    std::mutex mutex_;
    std::condition_variable wake_cv_;
    std::condition_variable done_cv_;
    std::function<void(size_t)> job_;
    std::atomic<size_t> next_index_{0};
    size_t item_count_ = 0;
    int participating_ = 0;
    int finished_ = 0;
    uint64_t generation_ = 0;
    bool shutdown_ = false;
};

// ---------------------------------------------------------------------------
// Vector backends: V double lanes per register.
// ---------------------------------------------------------------------------

struct ScalarOps {
    static constexpr int V = 1;
    using Reg = double;

    static Reg zero() { return 0.0; }
    static Reg add(Reg a, Reg b) { return a + b; }
    static Reg fma(Reg a, Reg b, Reg c) { return a * b + c; }
    static Reg broadcast(double value) { return value; }

    template <typename T>
    static Reg load_contiguous(const T* p) { return static_cast<double>(p[0]); }

    template <typename T>
    static void store(T* p, Reg value) { p[0] = static_cast<T>(value); }

    static Reg load_lanes(const double* lanes) { return lanes[0]; }

    template <typename T>
    static Reg load_strided(const T* row, int base, int /*step*/, int width) {
        int ix = base;  // V == 1: the single lane is output column ox
        return (ix >= 0 && ix < width) ? static_cast<double>(row[ix]) : 0.0;
    }
};

#if CONV2D_X86
#if defined(__AVX2__) && defined(__FMA__)
struct Avx2Ops {
    static constexpr int V = 4;
    using Reg = __m256d;

    static Reg zero() { return _mm256_setzero_pd(); }
    static Reg add(Reg a, Reg b) { return _mm256_add_pd(a, b); }
    static Reg fma(Reg a, Reg b, Reg c) { return _mm256_fmadd_pd(a, b, c); }
    static Reg broadcast(double value) { return _mm256_set1_pd(value); }

    static Reg load_contiguous(const float* p) {
        return _mm256_cvtps_pd(_mm_loadu_ps(p));
    }
    static Reg load_contiguous(const double* p) {
        return _mm256_loadu_pd(p);
    }
    static void store(float* p, Reg value) {
        _mm_storeu_ps(p, _mm256_cvtpd_ps(value));
    }
    static void store(double* p, Reg value) {
        _mm256_storeu_pd(p, value);
    }
    static Reg load_lanes(const double* lanes) {
        return _mm256_loadu_pd(lanes);
    }

    template <typename T>
    static Reg load_strided(const T* row, int base, int step, int width) {
        if constexpr (std::is_same_v<T, float>) {
            __m128i idx = _mm_setr_epi32(base, base + step,
                                         base + 2 * step,
                                         base + 3 * step);
            __m128i ok_lo = _mm_cmpgt_epi32(idx, _mm_set1_epi32(-1));
            __m128i ok_hi = _mm_cmplt_epi32(idx, _mm_set1_epi32(width));
            __m128 mask = _mm_castsi128_ps(_mm_and_si128(ok_lo, ok_hi));
            __m128 gathered = _mm_mask_i32gather_ps(
                _mm_setzero_ps(), row, idx, mask, 4);
            return _mm256_cvtps_pd(gathered);
        } else {
            double lanes[V];
            for (int lane = 0; lane < V; ++lane) {
                int ix = base + lane * step;
                lanes[lane] = (ix >= 0 && ix < width)
                                  ? static_cast<double>(row[ix]) : 0.0;
            }
            return _mm256_loadu_pd(lanes);
        }
    }
};
#endif  // __AVX2__ && __FMA__

#if defined(__AVX512F__) && defined(__AVX512DQ__) && defined(__FMA__)
struct Avx512Ops {
    static constexpr int V = 8;
    using Reg = __m512d;

    static Reg zero() { return _mm512_setzero_pd(); }
    static Reg add(Reg a, Reg b) { return _mm512_add_pd(a, b); }
    static Reg fma(Reg a, Reg b, Reg c) {
        return _mm512_fmadd_pd(a, b, c);
    }
    static Reg broadcast(double value) { return _mm512_set1_pd(value); }

    static Reg load_contiguous(const float* p) {
        return _mm512_cvtps_pd(_mm256_loadu_ps(p));
    }
    static Reg load_contiguous(const double* p) {
        return _mm512_loadu_pd(p);
    }
    static void store(float* p, Reg value) {
        _mm256_storeu_ps(p, _mm512_cvtpd_ps(value));
    }
    static void store(double* p, Reg value) {
        _mm512_storeu_pd(p, value);
    }
    static Reg load_lanes(const double* lanes) {
        return _mm512_loadu_pd(lanes);
    }

    template <typename T>
    static Reg load_strided(const T* row, int base, int step, int width) {
        if constexpr (std::is_same_v<T, float>) {
            __m512i idx = _mm512_setr_epi32(
                base, base + step, base + 2 * step, base + 3 * step,
                base + 4 * step, base + 5 * step, base + 6 * step,
                base + 7 * step, 0, 0, 0, 0, 0, 0, 0, 0);
            __mmask16 m_lo = _mm512_cmp_epi32_mask(
                idx, _mm512_setzero_si512(), _MM_CMPINT_GE);
            __mmask16 m_hi = _mm512_cmp_epi32_mask(
                idx, _mm512_set1_epi32(width), _MM_CMPINT_LT);
            __mmask16 bounds = _kand_mask16(m_lo, m_hi);
            __mmask16 mask = _kand_mask16(bounds, static_cast<__mmask16>(0xFF));
            __m512 gathered16 = _mm512_mask_i32gather_ps(
                _mm512_setzero_ps(), mask, idx, row, 4);
            __m256 gathered8 = _mm512_castps512_ps256(gathered16);
            return _mm512_cvtps_pd(gathered8);
        } else {
            double lanes[V];
            for (int lane = 0; lane < V; ++lane) {
                int ix = base + lane * step;
                lanes[lane] = (ix >= 0 && ix < width)
                                  ? static_cast<double>(row[ix]) : 0.0;
            }
            return _mm512_loadu_pd(lanes);
        }
    }
};
#endif  // __AVX512F__ && __AVX512DQ__ && __FMA__
#endif  // CONV2D_X86

// Exact scalar evaluation of one output pixel (used for edge columns,
// vector tails and the serial fallback). Every coordinate is bounds-checked.
template <typename T>
inline double pixel_scalar(const Params& p, const T* input, const T* weight,
                           const T* bias, int n, int k, int oy, int ox) {
    double acc = 0.0;
    for (int c = 0; c < p.C; ++c) {
        for (int kh = 0; kh < p.KH; ++kh) {
            int iy = oy * p.SH - p.PT + kh * p.DH;
            if (iy < 0 || iy >= p.H) continue;
            const T* row = input +
                (static_cast<size_t>(n) * p.C + c) * p.H * p.W +
                static_cast<size_t>(iy) * p.W;
            const T* wk = weight +
                (static_cast<size_t>(k) * p.C + c) * p.KH * p.KW +
                static_cast<size_t>(kh) * p.KW;
            for (int kw = 0; kw < p.KW; ++kw) {
                int ix = ox * p.SW - p.PL + kw * p.DW;
                if (ix < 0 || ix >= p.W) continue;
                acc += static_cast<double>(row[ix]) *
                       static_cast<double>(wk[kw]);
            }
        }
    }
    if (p.has_bias) acc += static_cast<double>(bias[k]);
    return acc;
}

// Interleaved group of `Blocks` vector blocks (each block is Ops::V output
// columns). The tap loop updates all Blocks independent accumulator chains
// in the same iteration, which hides FMA/gather latency. Blocks is a compile
// time constant so the inner block loop is fully unrolled and accumulators
// stay in registers.
template <int Blocks, typename T, class Ops>
inline void run_contig_group(const Params& p, const T* input,
                             const T* weight, const T* bias, T* yrow,
                             int n, int k, int oy, int start) {
    constexpr int V = Ops::V;
    typename Ops::Reg acc[Blocks];
#pragma GCC unroll 4
    for (int b = 0; b < Blocks; ++b) acc[b] = Ops::zero();

    for (int c = 0; c < p.C; ++c) {
        for (int kh = 0; kh < p.KH; ++kh) {
            int iy = oy * p.SH - p.PT + kh * p.DH;
            if (iy < 0 || iy >= p.H) continue;
            const T* row = input +
                (static_cast<size_t>(n) * p.C + c) * p.H * p.W +
                static_cast<size_t>(iy) * p.W;
            const T* wk = weight +
                (static_cast<size_t>(k) * p.C + c) * p.KH * p.KW +
                static_cast<size_t>(kh) * p.KW;
            for (int kw = 0; kw < p.KW; ++kw) {
                typename Ops::Reg wvec = Ops::broadcast(
                    static_cast<double>(wk[kw]));
#pragma GCC unroll 4
                for (int b = 0; b < Blocks; ++b) {
                    int block_ox = start + b * V;
                    int src = block_ox - p.PL + kw * p.DW;
                    typename Ops::Reg values = Ops::load_contiguous(row + src);
                    acc[b] = Ops::fma(values, wvec, acc[b]);
                }
            }
        }
    }
    if (p.has_bias) {
        typename Ops::Reg bvec =
            Ops::broadcast(static_cast<double>(bias[k]));
#pragma GCC unroll 4
        for (int b = 0; b < Blocks; ++b) acc[b] = Ops::add(acc[b], bvec);
    }
#pragma GCC unroll 4
    for (int b = 0; b < Blocks; ++b) {
        Ops::store(yrow + start + b * V, acc[b]);
    }
}

template <int Blocks, typename T, class Ops>
inline void run_strided_group(const Params& p, const T* input,
                              const T* weight, const T* bias, T* yrow,
                              int n, int k, int oy, int start) {
    constexpr int V = Ops::V;
    typename Ops::Reg acc[Blocks];
#pragma GCC unroll 4
    for (int b = 0; b < Blocks; ++b) acc[b] = Ops::zero();

    for (int c = 0; c < p.C; ++c) {
        for (int kh = 0; kh < p.KH; ++kh) {
            int iy = oy * p.SH - p.PT + kh * p.DH;
            if (iy < 0 || iy >= p.H) continue;
            const T* row = input +
                (static_cast<size_t>(n) * p.C + c) * p.H * p.W +
                static_cast<size_t>(iy) * p.W;
            const T* wk = weight +
                (static_cast<size_t>(k) * p.C + c) * p.KH * p.KW +
                static_cast<size_t>(kh) * p.KW;
            for (int kw = 0; kw < p.KW; ++kw) {
                typename Ops::Reg wvec = Ops::broadcast(
                    static_cast<double>(wk[kw]));
#pragma GCC unroll 4
                for (int b = 0; b < Blocks; ++b) {
                    int block_ox = start + b * V;
                    int base = block_ox * p.SW - p.PL + kw * p.DW;
                    typename Ops::Reg values =
                        Ops::load_strided(row, base, p.SW, p.W);
                    acc[b] = Ops::fma(values, wvec, acc[b]);
                }
            }
        }
    }
    if (p.has_bias) {
        typename Ops::Reg bvec =
            Ops::broadcast(static_cast<double>(bias[k]));
#pragma GCC unroll 4
        for (int b = 0; b < Blocks; ++b) acc[b] = Ops::add(acc[b], bvec);
    }
#pragma GCC unroll 4
    for (int b = 0; b < Blocks; ++b) {
        Ops::store(yrow + start + b * V, acc[b]);
    }
}

// Compute one full output row yrow[0..OW). `Ops` selects the vector width
// and instruction set; accumulation is always double.
template <typename T, class Ops>
inline void run_row_impl(const Params& p, const T* input, const T* weight,
                         const T* bias, T* yrow, int n, int k, int oy) {
    const int ow = output_width(p);
    constexpr int V = Ops::V;
    // More independent chains on the wide AVX-512 backend to cover FMA
    // latency against its throughput; 4 is enough for AVX2/scalar.
    constexpr int B = 4;
    int ox = 0;

    if (p.SW == 1) {
        // Left edge columns whose contiguous block could start before the
        // image begin are evaluated scalar.
        int left_scalar_end = std::min(p.PL, ow);
        for (; ox < left_scalar_end; ++ox) {
            yrow[ox] = static_cast<T>(
                pixel_scalar(p, input, weight, bias, n, k, oy, ox));
        }

        // A block starting at `ox` with V lanes is provably in-bounds for
        // every tap iff ox + V <= W + PL - (KW-1)*DW.
        const int safe_right = p.W + p.PL - p.DW * (p.KW - 1);

        while (ox + B * V <= ow && ox + B * V <= safe_right) {
            run_contig_group<B, T, Ops>(p, input, weight, bias, yrow, n, k,
                                        oy, ox);
            ox += B * V;
        }
        while (ox + 2 * V <= ow && ox + 2 * V <= safe_right) {
            run_contig_group<2, T, Ops>(p, input, weight, bias, yrow, n, k,
                                        oy, ox);
            ox += 2 * V;
        }
        for (; ox + V <= ow && ox + V <= safe_right; ox += V) {
            run_contig_group<1, T, Ops>(p, input, weight, bias, yrow, n, k,
                                        oy, ox);
        }
    } else {
        while (ox + B * V <= ow) {
            run_strided_group<B, T, Ops>(p, input, weight, bias, yrow, n, k,
                                         oy, ox);
            ox += B * V;
        }
        while (ox + 2 * V <= ow) {
            run_strided_group<2, T, Ops>(p, input, weight, bias, yrow, n, k,
                                         oy, ox);
            ox += 2 * V;
        }
        for (; ox + V <= ow; ox += V) {
            run_strided_group<1, T, Ops>(p, input, weight, bias, yrow, n, k,
                                         oy, ox);
        }
    }

    // Right edge columns and the vector tail: exact scalar path.
    for (; ox < ow; ++ox) {
        yrow[ox] = static_cast<T>(
            pixel_scalar(p, input, weight, bias, n, k, oy, ox));
    }
}

template <typename T>
inline void row_scalar_entry(const Params& p, const T* x, const T* w,
                             const T* b, T* y, int n, int k, int oy) {
    run_row_impl<T, ScalarOps>(p, x, w, b, y, n, k, oy);
}

#if CONV2D_X86
// Defined in kernel_avx2.cpp / kernel_avx512.cpp, compiled with the
// matching -m flags so the intrinsics are valid in every translation unit.
void row_avx2_f32(const Params& p, const float* x, const float* w,
                 const float* b, float* y, int n, int k, int oy);
void row_avx2_f64(const Params& p, const double* x, const double* w,
                 const double* b, double* y, int n, int k, int oy);
void row_avx512_f32(const Params& p, const float* x, const float* w,
                    const float* b, float* y, int n, int k, int oy);
void row_avx512_f64(const Params& p, const double* x, const double* w,
                    const double* b, double* y, int n, int k, int oy);
#endif

// mode: 0 = scalar, 2 = AVX2+FMA, 512 = AVX-512.
template <typename T>
inline void dispatch_row(const Params& p, const T* x, const T* w,
                        const T* b, T* y, int n, int k, int oy, int mode) {
    if constexpr (std::is_same_v<T, float>) {
#if CONV2D_X86
        if (mode == 512) {
            row_avx512_f32(p, x, w, b, y, n, k, oy);
            return;
        }
        if (mode == 2) {
            row_avx2_f32(p, x, w, b, y, n, k, oy);
            return;
        }
#endif
        row_scalar_entry<T>(p, x, w, b, y, n, k, oy);
    } else {
#if CONV2D_X86
        if (mode == 512) {
            row_avx512_f64(p, x, w, b, y, n, k, oy);
            return;
        }
        if (mode == 2) {
            row_avx2_f64(p, x, w, b, y, n, k, oy);
            return;
        }
#endif
        row_scalar_entry<T>(p, x, w, b, y, n, k, oy);
    }
}

// 0 = scalar, 2 = AVX2, 512 = AVX-512.
inline int select_simd_mode() {
    static const int cached_mode = []() -> int {
#if CONV2D_X86
    __builtin_cpu_init();
    if (__builtin_cpu_supports("avx512f") &&
        __builtin_cpu_supports("avx512dq") &&
        __builtin_cpu_supports("fma")) {
        return 512;
    }
    if (__builtin_cpu_supports("avx2") && __builtin_cpu_supports("fma")) {
        return 2;
    }
#endif
    return 0;
    }();
    return cached_mode;
}

template <typename T>
inline Status execute(const Params& p, const T* input, const T* weight,
                      const T* bias, T* output) {
    if (!params_valid(p)) return Status::InvalidArg;
    if (p.N == 0) return Status::Ok;  // empty batch: nothing to produce
    const int oh = output_height(p);
    const int ow = output_width(p);
    if (oh <= 0 || ow <= 0) return Status::Ok;  // degenerate footprint
    if (input == nullptr || weight == nullptr || output == nullptr) {
        return Status::InvalidArg;
    }
    if (p.has_bias && bias == nullptr) return Status::InvalidArg;

    const int mode = select_simd_mode();
    const int threads = resolve_threads(p.threads);
    const size_t tiles = static_cast<size_t>(p.N) * p.K * oh;
    // For very small work the parallel dispatch overhead dominates; run the
    // same SIMD row kernel serially in the caller (identical math).
    const size_t estimated_taps =
        tiles * static_cast<size_t>(ow) * p.KW * p.KH * p.C;
    int effective_threads = threads;
    unsigned hw = std::thread::hardware_concurrency();
    if (hw > 0) effective_threads = std::min(effective_threads,
                                            static_cast<int>(hw));
    if (effective_threads > 1 && estimated_taps < 60000) {
        effective_threads = 1;
    }

    auto run_tile = [&](size_t tile) {
        int oy = static_cast<int>(tile % static_cast<size_t>(oh));
        size_t rest = tile / static_cast<size_t>(oh);
        int k = static_cast<int>(rest % static_cast<size_t>(p.K));
        int n = static_cast<int>(rest / static_cast<size_t>(p.K));
        T* yrow = output +
            (static_cast<size_t>(n) * p.K + k) * oh * ow +
            static_cast<size_t>(oy) * ow;
        dispatch_row<T>(p, input, weight, bias, yrow, n, k, oy, mode);
    };

    if (effective_threads <= 1) {
        for (size_t tile = 0; tile < tiles; ++tile) run_tile(tile);
    } else {
#ifdef _OPENMP
        // Static chunking over independent output rows: every tile is
        // computed by exactly one thread with the deterministic row kernel.
        #pragma omp parallel for num_threads(effective_threads) schedule(static)
        for (long long tile = 0;
             tile < static_cast<long long>(tiles); ++tile) {
            run_tile(static_cast<size_t>(tile));
        }
#else
        ThreadPool::instance().run(tiles, effective_threads, run_tile);
#endif
    }
    return Status::Ok;
}

}  // namespace conv2d

#endif  // CONV2D_CORE_HPP
