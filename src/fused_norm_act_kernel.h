#ifndef FUSED_NORM_ACT_KERNEL_H
#define FUSED_NORM_ACT_KERNEL_H

#include <cstddef>
#include <cstdint>

#if defined(_WIN32) || defined(__CYGWIN__)
#define FNA_API __declspec(dllexport)
#else
#define FNA_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* dtype codes, kept in sync with the Python layer */
#define FNA_FLOAT32 0
#define FNA_FLOAT64 1

/* activation codes */
#define FNA_ACT_GELU 0  /* exact erf-based GELU: x * 0.5 * (1 + erf(x / sqrt(2))) */
#define FNA_ACT_RELU 1
#define FNA_ACT_SILU 2  /* x * sigmoid(x) */
#define FNA_ACT_TANH 3
#define FNA_ACT_NONE 4

/*
 * Fused row-wise layer normalization + affine + activation.
 *
 * The kernel is fully stateless: every row recomputes its own mean/variance
 * from the caller's buffer. Nothing is cached between calls, so adjacent
 * batches can never share residual statistics and repeated calls on the same
 * input return bit-identical output.
 *
 * Statistics use Welford's online algorithm accumulated in double precision,
 * which stays numerically stable for near-constant inputs (extremely small
 * variance), heavy-tailed values and large offsets. No variance floor is
 * applied: when the true variance is zero the normalized output is exactly
 * zero rather than an arbitrary clamped value.
 *
 * Generic strides (in elements) support non-contiguous inputs without making
 * a private contiguous copy.
 *
 * Returns 0 on success, otherwise a negative FNA_ERR_* code.
 */
FNA_API int fna_fused_norm_act(
    const void* input,
    void* output,
    const void* weight,   /* may be NULL -> gamma = 1 */
    const void* bias,     /* may be NULL -> beta  = 0 */
    int dtype,
    size_t rows,
    size_t cols,
    ptrdiff_t in_stride_row,
    ptrdiff_t in_stride_col,
    ptrdiff_t out_stride_row,
    ptrdiff_t out_stride_col,
    int activation,
    double eps);

/* Total bytes of auxiliary (non input/output) storage currently held by the
 * library. The hot path allocates nothing, so this stays zero in steady state;
 * it exists so the Python layer can assert the <=20% memory budget. */
FNA_API int64_t fna_aux_bytes(void);

/* Peak auxiliary bytes observed since process start / last reset. */
FNA_API int64_t fna_aux_bytes_peak(void);
FNA_API void fna_aux_bytes_reset_peak(void);

/* Human readable message for an FNA_ERR_* code. */
FNA_API const char* fna_error_string(int code);

#define FNA_OK 0
#define FNA_ERR_NULL -1
#define FNA_ERR_DTYPE -2
#define FNA_ERR_ACT -3
#define FNA_ERR_EPS -4
#define FNA_ERR_STRIDE -5
#define FNA_ERR_DIM -6
#define FNA_ERR_ALIAS -7

#ifdef __cplusplus
}
#endif

#endif
