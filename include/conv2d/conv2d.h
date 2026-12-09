/*
 * conv2d.h - 2D cross-correlation convolution kernel, stable C ABI.
 *
 * Semantic contract (fixed for every call):
 *   - Tensors are row-major NCHW:
 *       input  [N][C][H][W]      element index (((n*C + c)*H + y)*W + x)
 *       weight [K][C][KH][KW]    element index (((k*C + c)*KH + kh)*KW + kw)
 *       bias   [K] (optional)
 *       output [N][K][OH][OW]   element index (((n*K + k)*OH + oy)*OW + ox)
 *   - This is cross-correlation (deep-learning "conv2d"), i.e. the kernel
 *     is NOT flipped:
 *       out[n,k,oy,ox] = bias[k] (if present) +
 *         sum_{c,kh,kw} input[n,c,
 *                 oy*stride_h + kh*dilation_h - pad_top,
 *                 ox*stride_w + kw*dilation_w - pad_left]
 *                        * weight[k,c,kh,kw]
 *     Out-of-range input coordinates contribute exactly zero (zero padding).
 *   - Output dimensions use the standard conv formula with floor division and
 *     are clamped to zero for degenerate shapes:
 *       OH = max(0, floor((H + pad_top + pad_bottom
 *                           - dilation_h*(KH-1) - 1) / stride_h) + 1)
 *       OW = max(0, floor((W + pad_left + pad_right
 *                           - dilation_w*(KW-1) - 1) / stride_w) + 1)
 *   - Results are always written in NCHW order. Every output element is
 *     computed exactly once; tail columns/rows use the scalar path, so no
 *     tail block is ever dropped.
 *   - The kernel is stateless apart from an internal worker thread pool;
 *     repeated calls with the same inputs are bit-identical and independent
 *     of the thread count.
 *
 * The optimized implementation accumulates in double precision even for
 * float32 inputs/weights and rounds only the final result, so the maximum
 * absolute deviation from a float64 high-precision reference is dominated by
 * output rounding and stays far below 1e-5 for normally scaled data.
 */
#ifndef CONV2D_CONV2D_H
#define CONV2D_CONV2D_H

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define CONV2D_VERSION_MAJOR 1
#define CONV2D_VERSION_MINOR 0
#define CONV2D_VERSION_PATCH 0
#define CONV2D_VERSION_STRING "1.0.0"

typedef enum conv2d_status {
    CONV2D_OK = 0,
    CONV2D_E_INVALID_ARG = 1,
    CONV2D_E_UNSUPPORTED = 2
} conv2d_status_t;

/*
 * All dimension fields must be positive except `batch`, which may be 0
 * (empty batch => the call succeeds and writes nothing). Padding fields are
 * the number of zero rows/columns inserted on each side independently.
 * `threads == 0` selects automatic sizing (physical cores); `threads == 1`
 * forces the fully serial path; larger values are hints for the total number
 * of worker participants.
 */
typedef struct conv2d_params {
    int batch;          /* N */
    int channels_in;    /* C (the task target is C == 1; general C works) */
    int channels_out;   /* K */
    int height;         /* H */
    int width;          /* W */
    int kernel_h;       /* KH */
    int kernel_w;       /* KW */
    int stride_h;       /* SH, >= 1 */
    int stride_w;       /* SW, >= 1 */
    int dilation_h;     /* DH, >= 1 */
    int dilation_w;     /* DW, >= 1 */
    int pad_top;        /* zero-padded rows above the image, >= 0 */
    int pad_bottom;     /* zero-padded rows below the image, >= 0 */
    int pad_left;       /* zero-padded columns left of the image, >= 0 */
    int pad_right;      /* zero-padded columns right of the image, >= 0 */
    int has_bias;       /* nonzero: `bias` points to K values */
    int threads;        /* 0 = auto, 1 = serial, >1 = requested participants */
} conv2d_params_t;

/* Compute OH/OW for a parameter set. Returns CONV2D_E_INVALID_ARG for bad
 * parameters; on success OH/OW are >= 0. */
int conv2d_output_dims(const conv2d_params_t *params,
                                    int *out_h, int *out_w);

/* Forward convolution. Pointers must be valid for the full tensor sizes when
 * batch > 0 and OH*OW > 0. `output` may alias neither input nor weight.
 * Returns CONV2D_OK on success. */
conv2d_status_t conv2d_forward_f32(const conv2d_params_t *params,
                                   const float *input,
                                   const float *weight,
                                   const float *bias,
                                   float *output);

/* Same operation for float64 tensors (accumulation stays in double). */
conv2d_status_t conv2d_forward_f64(const conv2d_params_t *params,
                                    const double *input,
                                    const double *weight,
                                    const double *bias,
                                    double *output);

/* One-call symmetric-padding convenience wrapper around conv2d_forward_f32.
 * pad_h/pad_w are applied on both sides. `threads` follows the struct rule.
 */
conv2d_status_t conv2d_run_f32(int batch, int channels_in, int channels_out,
                               int height, int width,
                               int kernel_h, int kernel_w,
                               int stride_h, int stride_w,
                               int dilation_h, int dilation_w,
                               int pad_h, int pad_w,
                               const float *input, const float *weight,
                               const float *bias, float *output,
                               int threads);

const char *conv2d_version(void);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* CONV2D_CONV2D_H */
