// conv2d.cpp - C ABI implementation for the conv2d kernel.
#include "conv2d/conv2d.h"

#include <cstring>

#include "conv2d_core.hpp"

namespace {

conv2d::Params to_internal(const conv2d_params_t& c) {
    conv2d::Params p;
    p.N = c.batch;
    p.C = c.channels_in;
    p.K = c.channels_out;
    p.H = c.height;
    p.W = c.width;
    p.KH = c.kernel_h;
    p.KW = c.kernel_w;
    p.SH = c.stride_h;
    p.SW = c.stride_w;
    p.DH = c.dilation_h;
    p.DW = c.dilation_w;
    p.PT = c.pad_top;
    p.PB = c.pad_bottom;
    p.PL = c.pad_left;
    p.PR = c.pad_right;
    p.has_bias = c.has_bias != 0;
    p.threads = c.threads;
    return p;
}

conv2d_status_t map_status(conv2d::Status s) {
    return s == conv2d::Status::Ok ? CONV2D_OK : CONV2D_E_INVALID_ARG;
}

}  // namespace

extern "C" int conv2d_output_dims(const conv2d_params_t* params,
                                  int* out_h, int* out_w) {
    if (params == nullptr || out_h == nullptr || out_w == nullptr) {
        return CONV2D_E_INVALID_ARG;
    }
    conv2d::Params p = to_internal(*params);
    if (!conv2d::params_valid(p)) return CONV2D_E_INVALID_ARG;
    *out_h = conv2d::output_height(p);
    *out_w = conv2d::output_width(p);
    return CONV2D_OK;
}

extern "C" conv2d_status_t conv2d_forward_f32(const conv2d_params_t* params,
                                             const float* input,
                                             const float* weight,
                                             const float* bias,
                                             float* output) {
    if (params == nullptr) return CONV2D_E_INVALID_ARG;
    conv2d::Params p = to_internal(*params);
    return map_status(conv2d::execute<float>(p, input, weight, bias, output));
}

extern "C" conv2d_status_t conv2d_forward_f64(const conv2d_params_t* params,
                                             const double* input,
                                             const double* weight,
                                             const double* bias,
                                             double* output) {
    if (params == nullptr) return CONV2D_E_INVALID_ARG;
    conv2d::Params p = to_internal(*params);
    return map_status(conv2d::execute<double>(p, input, weight, bias, output));
}

extern "C" conv2d_status_t conv2d_run_f32(
    int batch, int channels_in, int channels_out, int height, int width,
    int kernel_h, int kernel_w, int stride_h, int stride_w,
    int dilation_h, int dilation_w, int pad_h, int pad_w,
    const float* input, const float* weight, const float* bias,
    float* output, int threads) {
    conv2d_params_t params;
    std::memset(&params, 0, sizeof(params));
    params.batch = batch;
    params.channels_in = channels_in;
    params.channels_out = channels_out;
    params.height = height;
    params.width = width;
    params.kernel_h = kernel_h;
    params.kernel_w = kernel_w;
    params.stride_h = stride_h;
    params.stride_w = stride_w;
    params.dilation_h = dilation_h;
    params.dilation_w = dilation_w;
    params.pad_top = pad_h;
    params.pad_bottom = pad_h;
    params.pad_left = pad_w;
    params.pad_right = pad_w;
    params.has_bias = bias != nullptr ? 1 : 0;
    params.threads = threads;
    return conv2d_forward_f32(&params, input, weight, bias, output);
}

extern "C" const char* conv2d_version(void) {
    return CONV2D_VERSION_STRING;
}
