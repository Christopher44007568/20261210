// Minimal C++ consumer of the conv2d C ABI.
// Build (after ./build.sh):
//   g++ -O2 -std=c++17 -Iinclude examples/cpp_usage.cpp \
//       build/libconv2d.a -o /tmp/cpp_usage -lpthread
#include <cstdio>
#include <vector>
#include "conv2d/conv2d.h"

int main() {
    // One 1x5 single-channel image, 1x3 all-ones kernel, left padding 1.
    conv2d_params_t p{};
    p.batch = 1;
    p.channels_in = 1;
    p.channels_out = 1;
    p.height = 1;
    p.width = 5;
    p.kernel_h = 1;
    p.kernel_w = 3;
    p.stride_h = p.stride_w = 1;
    p.dilation_h = p.dilation_w = 1;
    p.pad_top = p.pad_bottom = 0;
    p.pad_left = 1;
    p.pad_right = 0;
    p.has_bias = 0;
    p.threads = 0;  // auto: runtime SIMD dispatch + worker pool

    int oh = 0, ow = 0;
    if (conv2d_output_dims(&p, &oh, &ow) != CONV2D_OK) return 1;

    std::vector<float> input = {1.f, 2.f, 3.f, 4.f, 5.f};
    std::vector<float> weight = {1.f, 1.f, 1.f};
    std::vector<float> output(static_cast<size_t>(p.batch) * p.channels_out *
                              oh * ow);

    conv2d_status_t st = conv2d_forward_f32(
        &p, input.data(), weight.data(), nullptr, output.data());
    if (st != CONV2D_OK) return 2;

    std::printf("version=%s output %dx%d:", conv2d_version(), oh, ow);
    for (float v : output) std::printf(" %.0f", v);
    std::printf("\n");  // expects: 3 6 9 12
    return 0;
}
