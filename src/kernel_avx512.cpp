// kernel_avx512.cpp - AVX-512 (F/DQ) row kernel, compiled with
// -mavx512f -mavx512dq -mfma.
#include "conv2d_core.hpp"

namespace conv2d {

#if defined(__AVX512F__) && defined(__AVX512DQ__) && defined(__FMA__)
void row_avx512_f32(const Params& p, const float* x, const float* w,
                     const float* b, float* y, int n, int k, int oy) {
    run_row_impl<float, Avx512Ops>(p, x, w, b, y, n, k, oy);
}

void row_avx512_f64(const Params& p, const double* x, const double* w,
                   const double* b, double* y, int n, int k, int oy) {
    run_row_impl<double, Avx512Ops>(p, x, w, b, y, n, k, oy);
}
#else
// No AVX-512 compile target: correct scalar fallback.
void row_avx512_f32(const Params& p, const float* x, const float* w,
                   const float* b, float* y, int n, int k, int oy) {
    row_scalar_entry<float>(p, x, w, b, y, n, k, oy);
}

void row_avx512_f64(const Params& p, const double* x, const double* w,
                   const double* b, double* y, int n, int k, int oy) {
    row_scalar_entry<double>(p, x, w, b, y, n, k, oy);
}
#endif

}  // namespace conv2d
