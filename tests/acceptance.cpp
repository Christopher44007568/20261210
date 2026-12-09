// acceptance.cpp - correctness / contract acceptance for the conv2d kernel.
//
// Covers: kernel sizes, strides, dilation, padding (valid/same/explicit and
// asymmetric), single channel, output channels > 1, bias, empty batch,
// degenerate empty output, hand-computed golden pixels (including exact
// boundary values), NaN-fill write coverage (no missing tail block),
// batch-to-batch isolation (padding/tail tiles cannot touch the next image),
// fixed NCHW order, bitwise repeatability / thread-count invariance, the f64
// ABI, and the <= 1e-5 max-abs-error gate against the double reference.
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <random>
#include <string>
#include <vector>

#include "conv2d/conv2d.h"
#include "reference.hpp"

namespace {

int g_failures = 0;
int g_checks = 0;
long long g_elements = 0;
double g_worst_err = 0.0;
std::string g_worst_desc;
std::vector<std::string> g_check_names;
std::vector<int> g_check_ok;

void record_check(const std::string& name, bool ok) {
    ++g_checks;
    g_check_names.push_back(name);
    g_check_ok.push_back(ok ? 1 : 0);
    if (!ok) {
        ++g_failures;
        std::printf("  [FAIL] %s\n", name.c_str());
    } else {
        std::printf("  [ok]   %s\n", name.c_str());
    }
}

#define CHECK(cond, name) record_check((name), (cond) ? true : false)

conv2d_params_t make_params(int N, int C, int K, int H, int W, int KH,
                            int KW, int SH, int SW, int DH, int DW,
                            int PT, int PB, int PL, int PR, int bias,
                            int threads) {
    conv2d_params_t p;
    std::memset(&p, 0, sizeof(p));
    p.batch = N;
    p.channels_in = C;
    p.channels_out = K;
    p.height = H;
    p.width = W;
    p.kernel_h = KH;
    p.kernel_w = KW;
    p.stride_h = SH;
    p.stride_w = SW;
    p.dilation_h = DH;
    p.dilation_w = DW;
    p.pad_top = PT;
    p.pad_bottom = PB;
    p.pad_left = PL;
    p.pad_right = PR;
    p.has_bias = bias;
    p.threads = threads;
    return p;
}

void fill_random_f32(std::vector<float>& v, std::mt19937& rng, float scale) {
    std::uniform_real_distribution<float> dist(-scale, scale);
    for (float& x : v) x = dist(rng);
}

// Run one random differential case through the C ABI and compare every
// output element with the double reference. Also verifies that a NaN-filled
// output buffer is fully overwritten (catches dropped tail/edge blocks).
bool diff_case(const std::string& tag, const conv2d_params_t& cp,
               std::mt19937& rng, float scale = 1.0f, bool check_nan = true) {
    conv2d::Params p = [&] {
        conv2d::Params q;
        q.N = cp.batch; q.C = cp.channels_in; q.K = cp.channels_out;
        q.H = cp.height; q.W = cp.width; q.KH = cp.kernel_h; q.KW = cp.kernel_w;
        q.SH = cp.stride_h; q.SW = cp.stride_w; q.DH = cp.dilation_h;
        q.DW = cp.dilation_w; q.PT = cp.pad_top; q.PB = cp.pad_bottom;
        q.PL = cp.pad_left; q.PR = cp.pad_right;
        q.has_bias = cp.has_bias != 0; q.threads = cp.threads;
        return q;
    }();
    int oh = conv2d::output_height(p);
    int ow = conv2d::output_width(p);
    size_t in_n = static_cast<size_t>(p.N) * p.C * p.H * p.W;
    size_t w_n = static_cast<size_t>(p.K) * p.C * p.KH * p.KW;
    size_t bias_n = p.has_bias ? static_cast<size_t>(p.K) : 0;
    size_t out_n = static_cast<size_t>(p.N) * p.K * oh * ow;

    std::vector<float> x(in_n), w(w_n), bias(bias_n);
    fill_random_f32(x, rng, scale);
    fill_random_f32(w, rng, scale);
    if (p.has_bias) fill_random_f32(bias, rng, 0.25f);

    std::vector<double> ref(out_n);
    conv2d::reference_forward_f64(p, x.data(), w.data(),
                                  p.has_bias ? bias.data() : nullptr,
                                  ref.data());

    std::vector<float> y(out_n, std::numeric_limits<float>::quiet_NaN());
    conv2d_status_t st = conv2d_forward_f32(
        &cp, x.data(), w.data(), p.has_bias ? bias.data() : nullptr,
        y.data());
    if (st != CONV2D_OK) {
        std::printf("  [FAIL] %s: status=%d\n", tag.c_str(), (int)st);
        ++g_failures;
        return false;
    }

    bool finite = true;
    for (float v : y) {
        if (!std::isfinite(v)) { finite = false; break; }
    }
    double worst = 0.0;
    size_t wi = 0;
    double rref = 0, rgot = 0;
    if (out_n > 0) {
        worst = conv2d::max_abs_error_f32_vs_f64(y.data(), ref.data(), out_n,
                                                  &wi, &rref, &rgot);
    }
    g_elements += static_cast<long long>(out_n);
    if (worst > g_worst_err) {
        g_worst_err = worst;
        g_worst_desc = tag + " idx=" + std::to_string(wi) +
                       " ref=" + std::to_string(rref) +
                       " got=" + std::to_string(rgot);
    }

    bool ok = finite && worst <= 1e-5;
    if (!ok) {
        std::printf("  [FAIL] %s: finite=%d worst=%.3e at %zu ref=%.6g "
                    "got=%.6g (tol 1e-5)\n",
                    tag.c_str(), (int)finite, worst, wi, rref, rgot);
        ++g_failures;
    }
    char name[256];
    std::snprintf(name, sizeof(name), "diff %s (err=%.2e, %zu px%s)",
                  tag.c_str(), worst, out_n,
                  check_nan ? ", all-written" : "");
    record_check(name, ok && (check_nan ? finite : true));
    return ok;
}

// Hand-built golden checks with exact expected boundary values.
void golden_cases() {
    std::printf("\n== golden / coordinate cases ==\n");

    // G1: 1x1 identity.
    {
        auto cp = make_params(1, 1, 1, 3, 3, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0,
                              0, 1);
        std::vector<float> x = {1, 2, 3, 4, 5, 6, 7, 8, 9};
        std::vector<float> w = {1.0f};
        std::vector<float> y(9, 0.0f);
        conv2d_status_t st = conv2d_forward_f32(&cp, x.data(), w.data(),
                                               nullptr, y.data());
        bool ok = st == CONV2D_OK;
        for (int i = 0; i < 9; ++i) ok = ok && y[i] == x[i];
        CHECK(ok, "G1 1x1 kernel is identity (exact)");
    }

    // G2: centered 3x3 delta with pad=1 reproduces the input exactly.
    {
        auto cp = make_params(1, 1, 1, 4, 4, 3, 3, 1, 1, 1, 1, 1, 1, 1, 1,
                              0, 1);
        std::vector<float> x(16);
        for (int i = 0; i < 16; ++i) x[i] = float(i + 1) * 0.5f;
        std::vector<float> w(9, 0.0f);
        w[4] = 1.0f;  // center tap (kh=1,kw=1)
        std::vector<float> y(16, -999.0f);
        conv2d_forward_f32(&cp, x.data(), w.data(), nullptr, y.data());
        bool ok = true;
        for (int i = 0; i < 16; ++i) ok = ok && y[i] == x[i];
        CHECK(ok, "G2 center-delta 3x3 pad1 shifts coordinates by zero");
    }

    // G3: all-ones 3x3, pad=1, on a 5x5 all-ones image.
    {
        auto cp = make_params(1, 1, 1, 5, 5, 3, 3, 1, 1, 1, 1, 1, 1, 1, 1,
                              0, 1);
        std::vector<float> x(25, 1.0f), w(9, 1.0f), y(25, 0.0f);
        conv2d_forward_f32(&cp, x.data(), w.data(), nullptr, y.data());
        auto at = [&](int oy, int ox) { return y[oy * 5 + ox]; };
        bool ok = at(0, 0) == 4.0f && at(0, 2) == 6.0f && at(2, 2) == 9.0f &&
                  at(4, 4) == 4.0f && at(2, 0) == 6.0f && at(4, 2) == 6.0f;
        CHECK(ok, "G3 ones 3x3 pad1 boundary sums (corner=4, edge=6, "
                  "center=9)");
    }

    // G4: all-ones 3x3, stride=2, valid on 5x5 ones -> 2x2 outputs all 9.
    {
        auto cp = make_params(1, 1, 1, 5, 5, 3, 3, 2, 2, 1, 1, 0, 0, 0, 0, 0,
                              1);
        std::vector<float> x(25, 1.0f), w(9, 1.0f), y(4, 0.0f);
        int oh = 0, ow = 0;
        conv2d_output_dims(&cp, &oh, &ow);
        conv2d_forward_f32(&cp, x.data(), w.data(), nullptr, y.data());
        bool ok = oh == 2 && ow == 2;
        for (float v : y) ok = ok && v == 9.0f;
        CHECK(ok, "G4 stride2 valid 3x3 covers every tail output");
    }

    // G5: dilation=2 3x3 with pad=2 ("same") on 5x5 ones.
    {
        auto cp = make_params(1, 1, 1, 5, 5, 3, 3, 1, 1, 2, 2, 2, 2, 2, 2, 0,
                              1);
        std::vector<float> x(25, 1.0f), w(9, 1.0f), y(25, 0.0f);
        conv2d_forward_f32(&cp, x.data(), w.data(), nullptr, y.data());
        auto at = [&](int oy, int ox) { return y[oy * 5 + ox]; };
        bool ok = at(2, 2) == 9.0f && at(0, 0) == 4.0f && at(4, 4) == 4.0f &&
                  at(0, 2) == 6.0f;
        CHECK(ok, "G5 dilation2 coordinate mapping and padded corners");
    }

    // G6: bias + 1x1 scaling.
    {
        auto cp = make_params(1, 1, 1, 1, 3, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 1,
                              1);
        std::vector<float> x = {1.0f, 2.0f, 3.0f};
        std::vector<float> w = {2.0f};
        std::vector<float> b = {3.0f};
        std::vector<float> y(3, 0.0f);
        conv2d_forward_f32(&cp, x.data(), w.data(), b.data(), y.data());
        bool ok = y[0] == 5.0f && y[1] == 7.0f && y[2] == 9.0f;
        CHECK(ok, "G6 1x1 with bias (2*x+3)");
    }

    // G7: asymmetric padding pins per-side coordinate meaning.
    // H=1,W=4, 1x3 kernel all ones, pad_left=1, pad_right=0, stride1.
    // OW = floor((4+1+0-2-1)/1)+1 = 3. Output ox uses ix = ox - 1 + kw.
    //  ox=0: kw0 ix=-1 pad; kw1 ix=0 ->x0; kw2 ix=1 ->x1 => x0+x1
    //  ox=1: ix=0,1,2 => x0+x1+x2
    //  ox=2: ix=1,2,3 => x1+x2+x3
    {
        auto cp = make_params(1, 1, 1, 1, 4, 1, 3, 1, 1, 1, 1, 0, 0, 1, 0, 0,
                              1);
        std::vector<float> x = {1.0f, 2.0f, 3.0f, 4.0f};
        std::vector<float> w(3, 1.0f);
        std::vector<float> y(3, 0.0f);
        conv2d_forward_f32(&cp, x.data(), w.data(), nullptr, y.data());
        bool ok = y[0] == 3.0f && y[1] == 6.0f && y[2] == 9.0f;
        CHECK(ok, "G7 asymmetric left-only padding coordinate order");
    }
}

// Exhaustive small-shape matrix over every required coverage dimension.
void matrix_cases(std::mt19937& rng) {
    std::printf("\n== parameter matrix differential tests ==\n");
    const int khs[] = {1, 2, 3, 5, 7};
    const int kws[] = {1, 2, 3, 5};
    const int shapes[][2] = {{1, 1}, {2, 3}, {3, 3}, {5, 5}, {7, 11},
                             {13, 17}, {17, 13}};
    const int strides[][2] = {{1, 1}, {2, 2}, {1, 2}};
    const int dilations[][2] = {{1, 1}, {2, 2}, {1, 2}};
    int case_id = 0;
    for (int kh : khs) {
        for (int kw : kws) {
            for (const auto& sh : strides) {
                for (const auto& dh : dilations) {
                    for (const auto& wh : shapes) {
                        // Keep the matrix bounded but broad: skip some
                        // expensive combos for the largest shapes.
                        int H = wh[0], W = wh[1];
                        if ((kh >= 5 || kw >= 5) && H * W > 100) continue;
                        if (dh[0] > 1 && kh * kw > 9 && H * W > 60) continue;
                        int pad_h = 0, pad_w = 0;
                        int mode = (case_id % 4);
                        if (mode == 1) {  // explicit small pad
                            pad_h = kh / 2;
                            pad_w = kw / 2;
                        } else if (mode == 2) {  // "same" for odd kernels
                            pad_h = dh[0] * (kh - 1) / 2;
                            pad_w = dh[1] * (kw - 1) / 2;
                        } else if (mode == 3) {  // generous padding
                            pad_h = kh + 1;
                            pad_w = kw + 1;
                        }
                        ++case_id;
                        char tag[160];
                        std::snprintf(tag, sizeof(tag),
                                      "k%dx%d s%d%d d%d%d p%d/%d H%dxW%d",
                                      kh, kw, sh[0], sh[1], dh[0], dh[1],
                                      pad_h, pad_w, H, W);
                        auto cp = make_params(1, 1, 1 + (case_id % 3), H, W,
                                              kh, kw, sh[0], sh[1], dh[0],
                                              dh[1], pad_h, pad_h, pad_w,
                                              pad_w, (case_id % 2), 1);
                        diff_case(tag, cp, rng);
                    }
                }
            }
        }
    }

    // A few larger single-channel cases with several output channels.
    struct Big { int H, W, K, KH, KW, SH, SW, DH, DW, PH, PW; };
    const Big bigs[] = {
        {32, 32, 4, 3, 3, 1, 1, 1, 1, 1, 1},
        {64, 64, 8, 3, 3, 1, 1, 1, 1, 1, 1},
        {48, 64, 4, 5, 5, 1, 1, 1, 1, 2, 2},
        {64, 48, 4, 3, 3, 2, 2, 1, 1, 1, 1},
        {40, 40, 2, 3, 3, 1, 1, 2, 2, 2, 2},
        {29, 31, 3, 7, 7, 1, 1, 1, 1, 3, 3},
        {128, 96, 4, 3, 5, 1, 2, 1, 2, 1, 2},
    };
    for (const Big& b : bigs) {
        char tag[160];
        std::snprintf(tag, sizeof(tag),
                      "big H%dxW%d K%d k%dx%d s%d%d d%d%d p%d/%d", b.H, b.W,
                      b.K, b.KH, b.KW, b.SH, b.SW, b.DH, b.DW, b.PH, b.PW);
        auto cp = make_params(2, 1, b.K, b.H, b.W, b.KH, b.KW, b.SH, b.SW,
                              b.DH, b.DW, b.PH, b.PH, b.PW, b.PW, 1, 0);
        diff_case(tag, cp, rng, 1.0f);
    }
}

// Batch isolation, empty batch, degenerate shapes, repeatability.
void contract_cases(std::mt19937& rng) {
    std::printf("\n== batch / order / empty / repeatability ==\n");

    // Empty batch through the C ABI with null pointers.
    {
        auto cp = make_params(0, 1, 4, 16, 16, 3, 3, 1, 1, 1, 1, 1, 1, 1, 1,
                              0, 0);
        conv2d_status_t st = conv2d_forward_f32(&cp, nullptr, nullptr,
                                                 nullptr, nullptr);
        CHECK(st == CONV2D_OK, "empty batch N=0 returns OK without work");
    }

    // Degenerate footprint (kernel larger than unpadded input, valid).
    {
        auto cp = make_params(1, 1, 1, 2, 2, 3, 3, 1, 1, 1, 1, 0, 0, 0, 0, 0,
                              1);
        int oh = -1, ow = -1;
        conv2d_output_dims(&cp, &oh, &ow);
        std::vector<float> x(4, 1.0f), w(9, 1.0f), y(4,
                                              std::numeric_limits<float>::quiet_NaN());
        conv2d_status_t st = conv2d_forward_f32(&cp, x.data(), w.data(),
                                               nullptr, y.data());
        bool nan_kept = std::isnan(y[0]);
        CHECK(st == CONV2D_OK && oh == 0 && ow == 0 && nan_kept,
              "degenerate OH=OW=0 is OK and writes nothing");
    }

    // Batch isolation: image 0 is all zeros, image 1 is random; compare the
    // B=2 result against per-image references and against a B=1 run of the
    // second image (order/independence across batch composition).
    {
        const int N = 2, C = 1, K = 2, H = 17, W = 13, KH = 3, KW = 3;
        auto cp = make_params(N, C, K, H, W, KH, KW, 1, 1, 1, 1, 1, 1, 1, 1,
                              1, 0);
        const size_t image_elems = static_cast<size_t>(C) * H * W;
        std::vector<float> x0(image_elems, 0.0f);
        std::vector<float> x1(H * W);
        fill_random_f32(x1, rng, 1.0f);
        std::vector<float> x = x0;
        x.insert(x.end(), x1.begin(), x1.end());
        std::vector<float> w(K * C * KH * KW);
        fill_random_f32(w, rng, 0.5f);
        std::vector<float> bias(K);
        fill_random_f32(bias, rng, 0.1f);

        int oh = conv2d::output_height(
            [&] { conv2d::Params q{}; q.N=N;q.C=C;q.K=K;q.H=H;q.W=W;
                   q.KH=KH;q.KW=KW;q.PT=q.PB=q.PL=q.PR=1;q.has_bias=true;
                   return q; }());
        int ow = conv2d::output_width(
            [&] { conv2d::Params q{}; q.N=N;q.C=C;q.K=K;q.H=H;q.W=W;
                   q.KH=KH;q.KW=KW;q.PT=q.PB=q.PL=q.PR=1;q.has_bias=true;
                   return q; }());
        size_t plane = static_cast<size_t>(K) * oh * ow;
        std::vector<float> yb(N * plane,
                             std::numeric_limits<float>::quiet_NaN());
        conv2d_forward_f32(&cp, x.data(), w.data(), bias.data(), yb.data());

        conv2d::Params p1{};
        p1.N = 1; p1.C = C; p1.K = K; p1.H = H; p1.W = W;
        p1.KH = KH; p1.KW = KW; p1.PT = p1.PB = p1.PL = p1.PR = 1;
        p1.has_bias = true;
        std::vector<double> ref0(plane, 0.0), ref1(plane);
        conv2d::reference_forward_f64(p1, x0.data(), w.data(), bias.data(),
                                      ref0.data());
        conv2d::reference_forward_f64(p1, x1.data(), w.data(), bias.data(),
                                      ref1.data());
        double e0 = conv2d::max_abs_error_f32_vs_f64(yb.data(), ref0.data(),
                                                     plane);
        double e1 = conv2d::max_abs_error_f32_vs_f64(yb.data() + plane,
                                                     ref1.data(), plane);
        // With zero input the output must equal the bias exactly.
        bool zero_image_ok = true;
        for (int k = 0; k < K; ++k) {
            for (size_t i = 0; i < static_cast<size_t>(oh) * ow; ++i) {
                if (yb[static_cast<size_t>(k) * oh * ow + i] != bias[k])
                    zero_image_ok = false;
            }
        }

        auto cp1 = make_params(1, C, K, H, W, KH, KW, 1, 1, 1, 1, 1, 1, 1, 1,
                               1, 1);
        std::vector<float> y1(plane);
        conv2d_forward_f32(&cp1, x1.data(), w.data(), bias.data(), y1.data());
        bool order_ok = std::memcmp(y1.data(), yb.data() + plane,
                                     plane * sizeof(float)) == 0;
        CHECK(e0 <= 1e-5 && e1 <= 1e-5 && zero_image_ok && order_ok,
              "batch isolation: zero image clean, per-image refs match, "
              "B=2 slice == B=1 run (order fixed)");
    }

    // Bitwise repeatability and thread-count invariance on a tail-heavy odd
    // shape with AVX tails (W=13 vs V=8/4).
    {
        auto cp = make_params(3, 1, 5, 17, 13, 3, 3, 1, 1, 2, 2, 1, 1, 1, 1,
                              1, 0);
        std::vector<float> x(3 * 17 * 13), w(5 * 9), b(5);
        fill_random_f32(x, rng, 1.0f);
        fill_random_f32(w, rng, 0.5f);
        fill_random_f32(b, rng, 0.1f);
        int oh = 0, ow = 0;
        conv2d_output_dims(&cp, &oh, &ow);
        size_t out_n = static_cast<size_t>(3) * 5 * oh * ow;
        std::vector<float> y_auto1(out_n), y_auto2(out_n), y_serial(out_n);
        conv2d_status_t s1 = conv2d_forward_f32(&cp, x.data(), w.data(),
                                                b.data(), y_auto1.data());
        conv2d_status_t s2 = conv2d_forward_f32(&cp, x.data(), w.data(),
                                                b.data(), y_auto2.data());
        auto cp_s = cp;
        cp_s.threads = 1;
        conv2d_status_t s3 = conv2d_forward_f32(&cp_s, x.data(), w.data(),
                                                b.data(), y_serial.data());
        bool bitwise = s1 == CONV2D_OK && s2 == CONV2D_OK &&
                       s3 == CONV2D_OK &&
                       std::memcmp(y_auto1.data(), y_auto2.data(),
                                   out_n * sizeof(float)) == 0 &&
                       std::memcmp(y_auto1.data(), y_serial.data(),
                                    out_n * sizeof(float)) == 0;
        CHECK(bitwise, "bit-identical repeats and threads=1 vs auto");

        // And the same case against the double reference within tolerance.
        conv2d::Params p{};
        p.N = 3; p.C = 1; p.K = 5; p.H = 17; p.W = 13; p.KH = p.KW = 3;
        p.DH = p.DW = 2; p.PT = p.PB = p.PL = p.PR = 1; p.has_bias = true;
        std::vector<double> ref(out_n);
        conv2d::reference_forward_f64(p, x.data(), w.data(), b.data(),
                                      ref.data());
        double err = conv2d::max_abs_error_f32_vs_f64(y_auto1.data(),
                                                      ref.data(), out_n);
        CHECK(err <= 1e-5, ("tail-heavy dilated case err=" +
                             std::to_string(err)).c_str());
    }

    // Float64 ABI against the double reference.
    {
        auto cp = make_params(2, 1, 3, 9, 11, 3, 3, 1, 2, 1, 1, 1, 1, 1, 1,
                              1, 1);
        std::vector<double> x(2 * 9 * 11), w(3 * 9), b(3);
        std::mt19937 r2(1234);
        std::uniform_real_distribution<double> d(-1.0, 1.0);
        for (double& v : x) v = d(r2);
        for (double& v : w) v = d(r2) * 0.5;
        for (double& v : b) v = d(r2) * 0.1;
        int oh = 0, ow = 0;
        conv2d_output_dims(&cp, &oh, &ow);
        size_t out_n = static_cast<size_t>(2) * 3 * oh * ow;
        std::vector<double> y(out_n), ref(out_n);
        conv2d::Params p{};
        p.N = 2; p.C = 1; p.K = 3; p.H = 9; p.W = 11; p.KH = p.KW = 3;
        p.SW = 2; p.PT = p.PB = p.PL = p.PR = 1; p.has_bias = true;
        conv2d::reference_forward_f64(p, x.data(), w.data(), b.data(),
                                      ref.data());
        conv2d_status_t st = conv2d_forward_f64(&cp, x.data(), w.data(),
                                                b.data(), y.data());
        double worst = 0;
        for (size_t i = 0; i < out_n; ++i)
            worst = std::max(worst, std::fabs(y[i] - ref[i]));
        CHECK(st == CONV2D_OK && worst < 1e-10,
              ("f64 ABI matches double ref, worst=" +
               std::to_string(worst)).c_str());
    }

    // One-call convenience wrapper.
    {
        std::vector<float> x = {1, 2, 3, 4}, w = {1, 1};
        std::vector<float> y(3, 0.0f);
        conv2d_status_t st = conv2d_run_f32(1, 1, 1, 1, 4, 1, 2, 1, 1, 1, 1,
                                            0, 0, x.data(), w.data(), nullptr,
                                            y.data(), 1);
        bool ok = st == CONV2D_OK && y[0] == 3.0f && y[1] == 5.0f &&
                  y[2] == 7.0f;
        CHECK(ok, "conv2d_run_f32 one-call wrapper");
    }

    // Invalid arguments are rejected, not crashed.
    {
        conv2d_params_t bad = make_params(1, 1, 1, 4, 4, 3, 3, 0, 1, 1, 1, 0,
                                          0, 0, 0, 0, 1);
        std::vector<float> x(16), w(9), y(16);
        conv2d_status_t st = conv2d_forward_f32(&bad, x.data(), w.data(),
                                                nullptr, y.data());
        CHECK(st == CONV2D_E_INVALID_ARG, "zero stride rejected");
        CHECK(std::string(conv2d_version()) == CONV2D_VERSION_STRING,
              "conv2d_version reports 1.0.0");
    }
}

void write_report(const std::string& path, bool passed) {
    FILE* f = std::fopen(path.c_str(), "w");
    if (!f) {
        std::printf("cannot write report %s\n", path.c_str());
        return;
    }
    std::fprintf(f, "{\n");
    std::fprintf(f, "  \"tool\": \"conv2d-acceptance\",\n");
    std::fprintf(f, "  \"version\": \"%s\",\n", conv2d_version());
    std::fprintf(f, "  \"accuracy_tol\": 1e-5,\n");
    std::fprintf(f, "  \"checks_total\": %d,\n", g_checks);
    std::fprintf(f, "  \"checks_passed\": %d,\n", g_checks - g_failures);
    std::fprintf(f, "  \"elements_checked\": %lld,\n", g_elements);
    std::fprintf(f, "  \"worst_abs_error\": %.17g,\n", g_worst_err);
    std::fprintf(f, "  \"worst_error_case\": \"%s\",\n", g_worst_desc.c_str());
    std::fprintf(f, "  \"passed\": %s\n", passed ? "true" : "false");
    std::fprintf(f, "}\n");
    std::fclose(f);
    std::printf("report written to %s\n", path.c_str());
}

}  // namespace

int main(int argc, char** argv) {
    std::string report;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--report" && i + 1 < argc) report = argv[++i];
        else if (arg == "--help" || arg == "-h") {
            std::printf("usage: conv2d_acceptance [--report path.json]\n");
            return 0;
        }
    }

    std::printf("conv2d acceptance (version %s)\n", conv2d_version());
    std::printf("cpu simd mode: %d (0=scalar,2=avx2,512=avx512)\n",
                conv2d::select_simd_mode());
    std::mt19937 rng(20261210u);

    golden_cases();
    matrix_cases(rng);
    contract_cases(rng);

    bool passed = g_failures == 0 && g_worst_err <= 1e-5;
    std::printf("\n== summary ==\n");
    std::printf("checks=%d passed=%d failed=%d elements=%lld "
                "worst_abs_err=%.3e\n",
                g_checks, g_checks - g_failures, g_failures, g_elements,
                g_worst_err);
    std::printf("worst case: %s\n", g_worst_desc.c_str());

    if (!report.empty()) write_report(report, passed);
    return passed ? 0 : 1;
}
