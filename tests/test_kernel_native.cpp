// Standalone, dependency-free checks for the C++ kernel itself.
// Build: g++ -O2 -std=c++17 -I src tests/test_kernel_native.cpp -o /tmp/kernel_test

#include <cassert>
#include <cstdint>
#include <iostream>
#include <vector>

#include "plan2rgb_kernel.h"

using plan2rgb::ChannelOrder;
using plan2rgb::KernelParams;
using plan2rgb::PlaneView;
using plan2rgb::run_planar_to_interleaved;

namespace {

void test_rescale_matches_round_half_up() {
    // 10 -> 8 bit exhaustive check over every input level.
    const std::size_t n = 1024;
    std::vector<std::uint16_t> src(n);
    std::vector<std::uint8_t> dst(n * 3);
    for (std::size_t i = 0; i < n; ++i) src[i] = static_cast<std::uint16_t>(i);

    PlaneView in[3];
    for (int c = 0; c < 3; ++c) {
        in[c] = PlaneView{reinterpret_cast<std::uint8_t*>(src.data()),
                          static_cast<std::ptrdiff_t>(n), 1};
    }
    PlaneView out{dst.data(), static_cast<std::ptrdiff_t>(n * 3), 1};
    KernelParams p{n, 1, 10, 8, ChannelOrder::RGB, false, in, out};
    run_planar_to_interleaved(p);

    for (std::size_t v = 0; v < n; ++v) {
        const auto expected = static_cast<std::uint32_t>(
            (v * 255 + 1023 / 2) / 1023);
        for (int c = 0; c < 3; ++c) {
            assert(dst[v * 3 + c] == expected);
        }
    }
}

void test_bgra_layout_and_last_row() {
    const std::size_t w = 5, h = 3;  // odd width
    std::vector<std::uint8_t> r(w * h), g(w * h), b(w * h), a(w * h);
    for (std::size_t i = 0; i < w * h; ++i) {
        r[i] = 10; g[i] = 20; b[i] = 30; a[i] = 40;
    }
    PlaneView in[4] = {
        {r.data(), static_cast<std::ptrdiff_t>(w), 1},
        {g.data(), static_cast<std::ptrdiff_t>(w), 1},
        {b.data(), static_cast<std::ptrdiff_t>(w), 1},
        {a.data(), static_cast<std::ptrdiff_t>(w), 1},
    };
    std::vector<std::uint8_t> out(w * 4 * h);
    PlaneView ov{out.data(), static_cast<std::ptrdiff_t>(w * 4), 1};
    KernelParams p{w, h, 8, 8, ChannelOrder::BGRA, true, in, ov};
    run_planar_to_interleaved(p);

    const std::size_t last = (h - 1) * w * 4;
    assert((out[last] == 30 && out[last + 1] == 20 &&
            out[last + 2] == 10 && out[last + 3] == 40));
}

void test_out_of_range_throws_even_on_last_pixel() {
    const std::size_t w = 2, h = 2;
    std::vector<std::uint16_t> plane(w * h, 512);
    plane[w * h - 1] = 1024;  // exceeds 10-bit max, final sample
    PlaneView in[3];
    for (int c = 0; c < 3; ++c) {
        in[c] = PlaneView{reinterpret_cast<std::uint8_t*>(plane.data()),
                          static_cast<std::ptrdiff_t>(w), 1};
    }
    std::vector<std::uint16_t> out(w * 3 * h);
    PlaneView ov{reinterpret_cast<std::uint8_t*>(out.data()),
                 static_cast<std::ptrdiff_t>(w * 3), 1};
    KernelParams p{w, h, 10, 10, ChannelOrder::RGB, false, in, ov};
    bool threw = false;
    try {
        run_planar_to_interleaved(p);
    } catch (const std::out_of_range&) {
        threw = true;
    }
    assert(threw);
}

void test_empty_is_noop() {
    PlaneView in[3] = {{nullptr, 0, 0}, {nullptr, 0, 0}, {nullptr, 0, 0}};
    PlaneView out{nullptr, 0, 0};
    KernelParams p{0, 4, 8, 8, ChannelOrder::RGB, false, in, out};
    run_planar_to_interleaved(p);  // must not throw or dereference
}

}  // namespace

int main() {
    test_rescale_matches_round_half_up();
    test_bgra_layout_and_last_row();
    test_out_of_range_throws_even_on_last_pixel();
    test_empty_is_noop();
    std::cout << "native kernel tests passed\n";
    return 0;
}
