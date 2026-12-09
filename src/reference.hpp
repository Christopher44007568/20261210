// reference.hpp - independent high-precision reference and the naive
// pointwise baseline used by the acceptance/benchmark binaries.
//
// The double reference is written with a different loop order and an
// explicit padded-coordinate fetch, so it does not share code with the
// optimized kernel beyond the Param/geometry definitions.
#ifndef CONV2D_REFERENCE_HPP
#define CONV2D_REFERENCE_HPP

#include <cstddef>
#include <cmath>

#include "conv2d_core.hpp"

namespace conv2d {

// Fetch one input element with implicit zero padding (all four sides).
template <typename T>
inline double ref_fetch(const Params& p, const T* input, int n, int c,
                        int iy, int ix) {
    if (iy < 0 || iy >= p.H || ix < 0 || ix >= p.W) return 0.0;
    return static_cast<double>(
        input[(static_cast<size_t>(n) * p.C + c) * p.H * p.W +
              static_cast<size_t>(iy) * p.W + ix]);
}

// High-precision ground truth: every multiply-add is accumulated in double.
// Writes OH*OW doubles per (n,k) plane into `output` (N*K*OH*OW).
template <typename T>
inline void reference_forward_f64(const Params& p, const T* input,
                                   const T* weight, const T* bias,
                                   double* output) {
    const int oh = output_height(p);
    const int ow = output_width(p);
    for (int n = 0; n < p.N; ++n) {
        for (int k = 0; k < p.K; ++k) {
            double* out_plane = output +
                (static_cast<size_t>(n) * p.K + k) * oh * ow;
            const T* w_plane = weight +
                static_cast<size_t>(k) * p.C * p.KH * p.KW;
            for (int oy = 0; oy < oh; ++oy) {
                for (int ox = 0; ox < ow; ++ox) {
                    double acc = 0.0;
                    for (int c = 0; c < p.C; ++c) {
                        const T* w_c = w_plane +
                            static_cast<size_t>(c) * p.KH * p.KW;
                        for (int kh = 0; kh < p.KH; ++kh) {
                            int iy = oy * p.SH + kh * p.DH - p.PT;
                            for (int kw = 0; kw < p.KW; ++kw) {
                                int ix = ox * p.SW + kw * p.DW - p.PL;
                                double wv = static_cast<double>(
                                    w_c[static_cast<size_t>(kh) * p.KW + kw]);
                                acc += ref_fetch(p, input, n, c, iy, ix) * wv;
                            }
                        }
                    }
                    if (p.has_bias) acc += static_cast<double>(bias[k]);
                    out_plane[static_cast<size_t>(oy) * ow + ox] = acc;
                }
            }
        }
    }
}

// Naive pointwise baseline: one scalar float accumulator per output pixel,
// explicit bounds checks, no SIMD, no threading. This is the 6x speed
// reference mandated by the task ("逐点实现").
inline void naive_pointwise_f32(const Params& p, const float* input,
                                const float* weight, const float* bias,
                                float* output) {
    const int oh = output_height(p);
    const int ow = output_width(p);
    for (int n = 0; n < p.N; ++n) {
        for (int k = 0; k < p.K; ++k) {
            float* out_plane = output +
                (static_cast<size_t>(n) * p.K + k) * oh * ow;
            for (int oy = 0; oy < oh; ++oy) {
                for (int ox = 0; ox < ow; ++ox) {
                    float acc = p.has_bias ? bias[k] : 0.0f;
                    for (int c = 0; c < p.C; ++c) {
                        for (int kh = 0; kh < p.KH; ++kh) {
                            int iy = oy * p.SH + kh * p.DH - p.PT;
                            if (iy < 0 || iy >= p.H) continue;
                            const float* row = input +
                                (static_cast<size_t>(n) * p.C + c) * p.H * p.W +
                                static_cast<size_t>(iy) * p.W;
                            const float* wk = weight +
                                (static_cast<size_t>(k) * p.C + c) *
                                    p.KH * p.KW +
                                static_cast<size_t>(kh) * p.KW;
                            for (int kw = 0; kw < p.KW; ++kw) {
                                int ix = ox * p.SW + kw * p.DW - p.PL;
                                if (ix < 0 || ix >= p.W) continue;
                                acc += row[ix] * wk[kw];
                            }
                        }
                    }
                    out_plane[static_cast<size_t>(oy) * ow + ox] = acc;
                }
            }
        }
    }
}

// Maximum absolute error between a float32 candidate and the double
// reference (the reference values are double; candidates are float).
inline double max_abs_error_f32_vs_f64(const float* candidate,
                                       const double* reference, size_t count,
                                       size_t* worst_index = nullptr,
                                       double* worst_ref = nullptr,
                                       double* worst_got = nullptr) {
    double worst = 0.0;
    size_t wi = 0;
    for (size_t i = 0; i < count; ++i) {
        double diff = std::fabs(static_cast<double>(candidate[i]) -
                                reference[i]);
        if (diff > worst) {
            worst = diff;
            wi = i;
        }
    }
    if (worst_index) *worst_index = wi;
    if (worst_ref) *worst_ref = reference[wi];
    if (worst_got) *worst_got = static_cast<double>(candidate[wi]);
    return worst;
}

}  // namespace conv2d

#endif  // CONV2D_REFERENCE_HPP
