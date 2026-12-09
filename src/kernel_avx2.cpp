// kernel_avx2.cpp - AVX2+FMA row kernel, compiled with -mavx2 -mfma.
#include "conv2d_core.hpp"

namespace conv2d {

#if defined(__AVX2__) && defined(__FMA__)
void row_avx2_f32(const Params& p, const float* x, const float* w,
                  const float* b, float* y, int n, int k, int oy) {
    run_row_impl<float, Avx2Ops>(p, x, w, b, y, n, k, oy);
}

void row_avx2_f64(const Params& p, const double* x, const double* w,
                  const double* b, double* y, int n, int k, int oy) {
    run_row_impl<double, Avx2Ops>(p, x, w, b, y, n, k, oy);
}
#else
// Compiled without AVX2 flags: provide correct scalar fallbacks so the
// library still links and runs (runtime dispatch will not select this).
void row_avx2_f32(const Params& p, const float* x, const float* w,
                  const float* b, float* y, int n, int k, int oy) {
    row_scalar_entry<float>(p, x, w, b, y, n, k, oy);
}

void row_avx2_f64(const Params& p, const double* x, const double* w,
                  const double* b, double* y, int n, int k, int oy) {
    row_scalar_entry<double>(p, x, w, b, y, n, k, oy);
}
#endif

}  // namespace conv2d
