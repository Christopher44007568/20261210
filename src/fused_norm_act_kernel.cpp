#include "fused_norm_act_kernel.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#ifdef _OPENMP
#include <omp.h>
#endif

namespace {

/*
 * Auxiliary-allocation telemetry. The compute path never allocates, so these
 * stay at zero; they are exposed through the C ABI so the Python test suite
 * can assert the <=20% memory budget from inside the library as well as via
 * independent RSS sampling.
 */
int64_t g_aux_bytes = 0;
int64_t g_aux_bytes_peak = 0;

/* ---- Welford online mean/variance, accumulated in double precision ---- */

struct Welford {
    double mean = 0.0;
    double m2 = 0.0;
    long long count = 0;
};

inline void welford_update(Welford& w, double x) {
    ++w.count;
    double delta = x - w.mean;
    w.mean += delta / static_cast<double>(w.count);
    double delta2 = x - w.mean;
    w.m2 += delta * delta2;
}

/* Merge two independent Welford accumulators (parallel/lane reduction). */
inline Welford welford_merge(const Welford& a, const Welford& b) {
    if (a.count == 0) return b;
    if (b.count == 0) return a;
    Welford out;
    double na = static_cast<double>(a.count);
    double nb = static_cast<double>(b.count);
    double nt = na + nb;
    double delta = b.mean - a.mean;
    out.count = a.count + b.count;
    out.mean = a.mean + delta * (nb / nt);
    out.m2 = a.m2 + b.m2 + delta * delta * (na * nb / nt);
    return out;
}

/* ---- activations, evaluated in double precision for accuracy ----
 *
 * Each activation is a distinct compile-time template instantiation rather
 * than a runtime switch inside the per-element loop. A switch there defeated
 * auto-vectorization (measured ~2-3x slowdown for even trivial ReLU); with the
 * kind fixed at compile time GCC vectorizes the none/relu/silu inner loops.
 * GELU keeps the exact libm erf and tanh keeps libm tanh. */
template <int Kind>
inline double activate(double x) {
    if constexpr (Kind == FNA_ACT_GELU) {
        static const double kInvSqrt2 = 0.70710678118654752440;
        return 0.5 * x * (1.0 + std::erf(x * kInvSqrt2));
    } else if constexpr (Kind == FNA_ACT_RELU) {
        /* Bit-mask ReLU. std::max(x, 0) carries NaN-ordering semantics that
         * GCC lowers to a scalar compare/branch sequence, defeating SIMD. The
         * sign-bit mask is branchless and vectorizes; NaN inputs propagate. */
        std::uint64_t bits;
        std::memcpy(&bits, &x, sizeof(bits));
        /* Sign bit set means negative: zero the whole word; positive and +0
         * keep their bits. -0.0 has the sign bit set and maps to +0.0. */
        std::uint64_t keep = (bits >> 63) ? 0ULL : bits;
        double result;
        std::memcpy(&result, &keep, sizeof(result));
        return result;
    } else if constexpr (Kind == FNA_ACT_SILU) {
        return x / (1.0 + std::exp(-x));
    } else if constexpr (Kind == FNA_ACT_TANH) {
        return std::tanh(x);
    } else {
        return x;  /* FNA_ACT_NONE */
    }
}

/*
 * First pass over one row: Welford statistics using 4 interleaved lanes so
 * the compiler can keep independent dependency chains in flight (ILP/SIMD).
 * Works for both contiguous and strided layouts.
 */
template <typename T>
Welford row_stats(const T* row, ptrdiff_t col_stride, size_t cols) {
    Welford lane[4];
    size_t j = 0;
    size_t limit4 = cols - (cols % 4);
    for (; j < limit4; j += 4) {
        welford_update(lane[0], static_cast<double>(row[(j + 0) * col_stride]));
        welford_update(lane[1], static_cast<double>(row[(j + 1) * col_stride]));
        welford_update(lane[2], static_cast<double>(row[(j + 2) * col_stride]));
        welford_update(lane[3], static_cast<double>(row[(j + 3) * col_stride]));
    }
    for (; j < cols; ++j) {
        welford_update(lane[0], static_cast<double>(row[j * col_stride]));
    }
    Welford merged = welford_merge(welford_merge(lane[0], lane[1]),
                                   welford_merge(lane[2], lane[3]));
    return merged;
}

/*
 * Second pass: normalize with the exact (un-floored) variance, apply the
 * optional affine transform and then the activation. Reads input again rather
 * than buffering a normalized copy, keeping auxiliary memory at O(1) per row.
 */
/* Affine mode is resolved at compile time so the per-element loop has no
 * runtime pointer branches, which otherwise blocked vectorization. */
enum AffineMode { AFFINE_NONE = 0, AFFINE_WEIGHT = 1, AFFINE_BIAS = 2,
                  AFFINE_BOTH = 3 };

template <typename T, int Kind, int Mode>
void row_apply(const T* in_row, T* out_row, ptrdiff_t in_col_stride,
               ptrdiff_t out_col_stride, size_t cols, const Welford& stats,
               const T* weight, const T* bias, double eps) {
    double variance = stats.count > 1 ? stats.m2 / static_cast<double>(stats.count)
                                      : 0.0;
    /* No artificial variance floor. When both the true variance and eps are
     * zero the row is exactly constant; define the normalized value as 0 (the
     * mean-centered numerator is 0 too) instead of evaluating 0/0 into NaN. */
    double denom = variance + eps;
    double inv_std = denom > 0.0 ? 1.0 / std::sqrt(denom) : 0.0;
    for (size_t j = 0; j < cols; ++j) {
        double x = static_cast<double>(in_row[j * in_col_stride]);
        double normalized = (x - stats.mean) * inv_std;
        if constexpr ((Mode & AFFINE_WEIGHT) != 0) {
            normalized *= static_cast<double>(weight[j]);
        }
        if constexpr ((Mode & AFFINE_BIAS) != 0) {
            normalized += static_cast<double>(bias[j]);
        }
        out_row[j * out_col_stride] =
            static_cast<T>(activate<Kind>(normalized));
    }
}

/*
 * Contiguous fast path. Unit column strides let GCC auto-vectorize both the
 * statistics and the normalize/activation loop; the generic strided path above
 * cannot because a runtime stride has no concrete SIMD access pattern. This
 * adds no buffers and changes no results, it only specializes the addressing.
 */
template <typename T>
Welford row_stats_contig(const T* row, size_t cols) {
    Welford lane[4];
    size_t j = 0;
    size_t limit4 = cols - (cols % 4);
    for (; j < limit4; j += 4) {
        welford_update(lane[0], static_cast<double>(row[j + 0]));
        welford_update(lane[1], static_cast<double>(row[j + 1]));
        welford_update(lane[2], static_cast<double>(row[j + 2]));
        welford_update(lane[3], static_cast<double>(row[j + 3]));
    }
    for (; j < cols; ++j) {
        welford_update(lane[0], static_cast<double>(row[j]));
    }
    return welford_merge(welford_merge(lane[0], lane[1]),
                         welford_merge(lane[2], lane[3]));
}

template <typename T, int Kind, int Mode>
void row_apply_contig(const T* in_row, T* out_row, size_t cols,
                      const Welford& stats, const T* weight, const T* bias,
                      double eps) {
    double variance = stats.count > 1 ? stats.m2 / static_cast<double>(stats.count)
                                      : 0.0;
    double denom = variance + eps;
    double inv_std = denom > 0.0 ? 1.0 / std::sqrt(denom) : 0.0;
    for (size_t j = 0; j < cols; ++j) {
        double normalized =
            (static_cast<double>(in_row[j]) - stats.mean) * inv_std;
        if constexpr ((Mode & AFFINE_WEIGHT) != 0) {
            normalized *= static_cast<double>(weight[j]);
        }
        if constexpr ((Mode & AFFINE_BIAS) != 0) {
            normalized += static_cast<double>(bias[j]);
        }
        out_row[j] = static_cast<T>(activate<Kind>(normalized));
    }
}

#ifdef _OPENMP
/*
 * Number of physical cores available to this process. SMT siblings share
 * execution resources and made row-parallel timing highly variable during
 * benchmarking (1.4ms..8.2ms with two SMT threads per core vs a steady ~2.6ms
 * on physical cores), so the kernel caps itself at the physical core count
 * unless OMP_NUM_THREADS is set explicitly. Falls back to the OpenMP default
 * when topology information is unavailable.
 */
int physical_core_limit() {
    if (std::getenv("OMP_NUM_THREADS") != nullptr) {
        return omp_get_max_threads();  /* explicit user choice wins */
    }
    /* Topology cannot change during the process lifetime; detect once. */
    static const int cached = []() {
#if defined(__linux__)
        constexpr int kMaxCpus = 1024;
        unsigned long long seen_keys[kMaxCpus] = {0};
        int core_count = 0;
        for (int cpu = 0; cpu < kMaxCpus; ++cpu) {
            char path[128];
            std::snprintf(path, sizeof(path),
                          "/sys/devices/system/cpu/cpu%d/topology/core_id", cpu);
            FILE* handle = std::fopen(path, "r");
            if (handle == nullptr) break;
            int core_id = 0;
            if (std::fscanf(handle, "%d", &core_id) != 1) {
                std::fclose(handle);
                break;
            }
            std::fclose(handle);

            char pkg_path[128];
            std::snprintf(pkg_path, sizeof(pkg_path),
                          "/sys/devices/system/cpu/cpu%d/topology/"
                          "physical_package_id",
                          cpu);
            int package_id = 0;
            FILE* pkg_handle = std::fopen(pkg_path, "r");
            if (pkg_handle != nullptr) {
                if (std::fscanf(pkg_handle, "%d", &package_id) != 1) {
                    package_id = 0;
                }
                std::fclose(pkg_handle);
            }
            unsigned long long key =
                (static_cast<unsigned long long>(package_id & 0xffff) << 32) |
                static_cast<unsigned long long>(core_id & 0xffffffffu);
            bool duplicate = false;
            for (int i = 0; i < core_count; ++i) {
                if (seen_keys[i] == key) {
                    duplicate = true;
                    break;
                }
            }
            if (!duplicate && core_count < kMaxCpus) {
                seen_keys[core_count++] = key;
            }
        }
        if (core_count > 0) return core_count;
#endif
        return omp_get_max_threads();
    }();
    return cached;
}
#endif

template <typename T, int Kind>
int run_kernel(const void* input, void* output, const void* weight,
               const void* bias, size_t rows, size_t cols,
               ptrdiff_t in_srow, ptrdiff_t in_scol,
               ptrdiff_t out_srow, ptrdiff_t out_scol, double eps) {
    const T* in = static_cast<const T*>(input);
    T* out = static_cast<T*>(output);
    const T* w = static_cast<const T*>(weight);
    const T* b = static_cast<const T*>(bias);

    if (rows == 0 || cols == 0) return FNA_OK;  /* empty tensor: nothing to do */

    const int affine_mode =
        (weight != nullptr ? AFFINE_WEIGHT : AFFINE_NONE) |
        (bias != nullptr ? AFFINE_BIAS : AFFINE_NONE);
    const bool contiguous = (in_scol == 1 && out_scol == 1);

#ifdef _OPENMP
    /*
     * Rows are independent (each row's statistics are self-contained), so row
     * parallelism needs no reduction and is bit-for-bit deterministic: output
     * element values never depend on thread count or scheduling.
     */
    long long row_count = static_cast<long long>(rows);
    int threads = std::min(physical_core_limit(),
                           static_cast<int>(std::min<long long>(row_count, 1024)));
    if (threads < 1) threads = 1;
    /* OpenMP fork/join costs ~0.2-0.3ms here, which dominates tensors below
     * roughly 200k elements. Staying serial for small workloads removes that
     * overhead while keeping identical output (rows are independent, so the
     * number of threads never affects values). */
    constexpr size_t kParallelMinElements = 1u << 18;  /* 262144 */
    if (rows * cols < kParallelMinElements) threads = 1;
    long long granularity = std::max<long long>(1, row_count / (64LL * threads));
#pragma omp parallel for schedule(static, granularity) num_threads(threads)
#endif
    for (long long r = 0; r < static_cast<long long>(rows); ++r) {
        const T* in_row = in + static_cast<ptrdiff_t>(r) * in_srow;
        T* out_row = out + static_cast<ptrdiff_t>(r) * out_srow;
        if (contiguous) {
            Welford stats = row_stats_contig<T>(in_row, cols);
            switch (affine_mode) {
                case AFFINE_WEIGHT:
                    row_apply_contig<T, Kind, AFFINE_WEIGHT>(in_row, out_row, cols, stats, w, b, eps);
                    break;
                case AFFINE_BIAS:
                    row_apply_contig<T, Kind, AFFINE_BIAS>(in_row, out_row, cols, stats, w, b, eps);
                    break;
                case AFFINE_BOTH:
                    row_apply_contig<T, Kind, AFFINE_BOTH>(in_row, out_row, cols, stats, w, b, eps);
                    break;
                default:
                    row_apply_contig<T, Kind, AFFINE_NONE>(in_row, out_row, cols, stats, w, b, eps);
                    break;
            }
        } else {
            Welford stats = row_stats<T>(in_row, in_scol, cols);
            switch (affine_mode) {
                case AFFINE_WEIGHT:
                    row_apply<T, Kind, AFFINE_WEIGHT>(in_row, out_row, in_scol,
                                                      out_scol, cols, stats, w, b, eps);
                    break;
                case AFFINE_BIAS:
                    row_apply<T, Kind, AFFINE_BIAS>(in_row, out_row, in_scol,
                                                    out_scol, cols, stats, w, b, eps);
                    break;
                case AFFINE_BOTH:
                    row_apply<T, Kind, AFFINE_BOTH>(in_row, out_row, in_scol,
                                                    out_scol, cols, stats, w, b, eps);
                    break;
                default:
                    row_apply<T, Kind, AFFINE_NONE>(in_row, out_row, in_scol,
                                                    out_scol, cols, stats, w, b, eps);
                    break;
            }
        }
    }
    return FNA_OK;
}

/* Resolve the runtime activation code to a compile-time instantiation once,
 * outside the per-row/per-element loops. */
template <typename T>
int dispatch_activation(int activation, const void* input, void* output,
                        const void* weight, const void* bias, size_t rows,
                        size_t cols, ptrdiff_t in_srow, ptrdiff_t in_scol,
                        ptrdiff_t out_srow, ptrdiff_t out_scol, double eps) {
    switch (activation) {
        case FNA_ACT_GELU:
            return run_kernel<T, FNA_ACT_GELU>(input, output, weight, bias,
                                               rows, cols, in_srow, in_scol,
                                               out_srow, out_scol, eps);
        case FNA_ACT_RELU:
            return run_kernel<T, FNA_ACT_RELU>(input, output, weight, bias,
                                               rows, cols, in_srow, in_scol,
                                               out_srow, out_scol, eps);
        case FNA_ACT_SILU:
            return run_kernel<T, FNA_ACT_SILU>(input, output, weight, bias,
                                               rows, cols, in_srow, in_scol,
                                               out_srow, out_scol, eps);
        case FNA_ACT_TANH:
            return run_kernel<T, FNA_ACT_TANH>(input, output, weight, bias,
                                               rows, cols, in_srow, in_scol,
                                               out_srow, out_scol, eps);
        default:
            return run_kernel<T, FNA_ACT_NONE>(input, output, weight, bias,
                                               rows, cols, in_srow, in_scol,
                                               out_srow, out_scol, eps);
    }
}

bool valid_dtype(int dtype) { return dtype == FNA_FLOAT32 || dtype == FNA_FLOAT64; }

bool valid_activation(int activation) {
    return activation >= 0 && activation <= 4;
}

/* True when the [base, base + span) byte windows intersect. */
bool windows_overlap(const void* a, size_t span_a, const void* b, size_t span_b) {
    if (a == nullptr || b == nullptr || span_a == 0 || span_b == 0) return false;
    const char* lo_a = static_cast<const char*>(a);
    const char* hi_a = lo_a + span_a;
    const char* lo_b = static_cast<const char*>(b);
    const char* hi_b = lo_b + span_b;
    return lo_a < hi_b && lo_b < hi_a;
}

/* Maximum byte span touched by a strided (rows x cols) view of element size. */
size_t view_span_bytes(size_t rows, size_t cols, ptrdiff_t srow, ptrdiff_t scol,
                       size_t elem_size) {
    if (rows == 0 || cols == 0) return 0;
    size_t row_span = static_cast<size_t>(cols - 1) * (scol < 0 ? -scol : scol);
    size_t total = (static_cast<size_t>(rows - 1) * (srow < 0 ? -srow : srow) +
                    row_span + 1) * elem_size;
    return total;
}

}  // namespace

extern "C" {

int fna_fused_norm_act(const void* input, void* output, const void* weight,
                       const void* bias, int dtype, size_t rows, size_t cols,
                       ptrdiff_t in_stride_row, ptrdiff_t in_stride_col,
                       ptrdiff_t out_stride_row, ptrdiff_t out_stride_col,
                       int activation, double eps) {
    if (rows > 0 && cols > 0) {
        if (input == nullptr || output == nullptr) return FNA_ERR_NULL;
    }
    if (!valid_dtype(dtype)) return FNA_ERR_DTYPE;
    if (!valid_activation(activation)) return FNA_ERR_ACT;
    if (!(eps >= 0.0) || eps >= 1.0) return FNA_ERR_EPS;
    if (rows > 0 && cols > 0) {
        /* Zero strides are degenerate; negative strides (reversed views) are
         * fully supported by the strided load/store path. */
        if (in_stride_col == 0 || out_stride_col == 0 ||
            in_stride_row == 0 || out_stride_row == 0) {
            return FNA_ERR_STRIDE;
        }
        size_t elem = dtype == FNA_FLOAT32 ? sizeof(float) : sizeof(double);
        size_t in_span = view_span_bytes(rows, cols, in_stride_row, in_stride_col, elem);
        size_t out_span = view_span_bytes(rows, cols, out_stride_row, out_stride_col, elem);
        /* Reject aliasing so an in-place write can never mutate the caller's
         * input; the kernel contract is read-only on `input`. */
        if (windows_overlap(input, in_span, output, out_span)) {
            return FNA_ERR_ALIAS;
        }
    }

    switch (dtype) {
        case FNA_FLOAT32:
            return dispatch_activation<float>(activation, input, output,
                                              weight, bias, rows, cols,
                                              in_stride_row, in_stride_col,
                                              out_stride_row, out_stride_col, eps);
        case FNA_FLOAT64:
            return dispatch_activation<double>(activation, input, output,
                                               weight, bias, rows, cols,
                                               in_stride_row, in_stride_col,
                                               out_stride_row, out_stride_col, eps);
        default:
            return FNA_ERR_DTYPE;
    }
}

int64_t fna_aux_bytes(void) { return g_aux_bytes; }

int64_t fna_aux_bytes_peak(void) { return g_aux_bytes_peak; }

void fna_aux_bytes_reset_peak(void) { g_aux_bytes_peak = g_aux_bytes; }

const char* fna_error_string(int code) {
    switch (code) {
        case FNA_OK: return "ok";
        case FNA_ERR_NULL: return "input/output pointer is null";
        case FNA_ERR_DTYPE: return "unsupported dtype (only float32/float64)";
        case FNA_ERR_ACT: return "unsupported activation";
        case FNA_ERR_EPS: return "eps must be in [0, 1)";
        case FNA_ERR_STRIDE: return "strides must be non-zero";
        case FNA_ERR_DIM: return "invalid dimension";
        case FNA_ERR_ALIAS: return "input and output buffers must not overlap";
        default: return "unknown error";
    }
}

}  // extern "C"
