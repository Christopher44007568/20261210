#include <cmath>
#include <cstdio>
#include <random>
#include <vector>
#include <string>
#include "conv2d/conv2d.h"
#include "reference.hpp"

using namespace conv2d;

int main() {
    std::mt19937 rng(987654321u);
    double global_worst = 0;
    std::string worst_desc;
    int failures = 0, cases = 0;

    auto check = [&](const std::string& tag, const conv2d_params_t& cp,
                    const std::vector<float>& x, const std::vector<float>& w,
                    const std::vector<float>& b, double scale_note) {
        Params p;
        p.N = cp.batch; p.C = cp.channels_in; p.K = cp.channels_out;
        p.H = cp.height; p.W = cp.width; p.KH = cp.kernel_h; p.KW = cp.kernel_w;
        p.SH = cp.stride_h; p.SW = cp.stride_w; p.DH = cp.dilation_h;
        p.DW = cp.dilation_w; p.PT = cp.pad_top; p.PB = cp.pad_bottom;
        p.PL = cp.pad_left; p.PR = cp.pad_right;
        p.has_bias = cp.has_bias != 0; p.threads = cp.threads;
        int oh = output_height(p), ow = output_width(p);
        size_t out_n = (size_t)p.N * p.K * oh * ow;
        std::vector<double> ref(out_n);
        reference_forward_f64(p, x.data(), w.data(),
                              p.has_bias ? b.data() : nullptr, ref.data());
        std::vector<float> y(out_n);
        auto st = conv2d_forward_f32(&cp, x.data(), w.data(),
                                     p.has_bias ? b.data() : nullptr, y.data());
        if (st != CONV2D_OK) { printf("STATUS FAIL %s st=%d\n", tag.c_str(), st); ++failures; return; }
        double worst = 0; size_t wi = 0; double rr=0, gg=0;
        if (out_n) worst = max_abs_error_f32_vs_f64(y.data(), ref.data(), out_n, &wi, &rr, &gg);
        ++cases;
        if (worst > global_worst) { global_worst = worst; worst_desc = tag; }
        // Gate only realistic normalized scales (scale_note <= 2).
        if (scale_note <= 2.0 && worst > 1e-5) {
            ++failures;
            printf("PREC FAIL %s worst=%.3e at %zu ref=%.6g got=%.6g\n",
                   tag.c_str(), worst, wi, rr, gg);
        }
        if (!std::isfinite(worst)) { ++failures; printf("NONFINITE %s\n", tag.c_str()); }
    };

    std::uniform_int_distribution<int> dN(1, 3), dK(1, 4), dH(1, 40), dW(1, 40);
    std::uniform_int_distribution<int> dKk(1, 7), dS(1, 3), dD(1, 3), dP(0, 4);
    std::uniform_real_distribution<float> du(-1.f, 1.f);

    for (int it = 0; it < 400; ++it) {
        int N = dN(rng), K = dK(rng), H = dH(rng), W = dW(rng);
        int KH = dKk(rng), KW = dKk(rng);
        int SH = dS(rng), SW = dS(rng), DH = dD(rng), DW = dD(rng);
        int PT = dP(rng), PB = dP(rng), PL = dP(rng), PR = dP(rng);
        // Sometimes force "same-ish" padding.
        if (it % 5 == 0) { PT = PB = DH*(KH-1)/2; PL = PR = DW*(KW-1)/2; }
        bool bias = (it % 2 == 0);
        int threads = (it % 3 == 0) ? 1 : 0;
        conv2d_params_t cp{};
        cp.batch=N; cp.channels_in=1; cp.channels_out=K; cp.height=H; cp.width=W;
        cp.kernel_h=KH; cp.kernel_w=KW; cp.stride_h=SH; cp.stride_w=SW;
        cp.dilation_h=DH; cp.dilation_w=DW; cp.pad_top=PT; cp.pad_bottom=PB;
        cp.pad_left=PL; cp.pad_right=PR; cp.has_bias=bias?1:0; cp.threads=threads;
        size_t xn=(size_t)N*H*W, wn=(size_t)K*KH*KW;
        std::vector<float> x(xn), w(wn), b(K);
        float scale = (it % 7 == 0) ? 2.0f : 1.0f;
        int dist = it % 4;
        for (float& v : x) {
            if (dist == 0) v = du(rng)*scale;
            else if (dist == 1) v = (rng()%2 ? 1.f : -1.f)*scale;  // ±1
            else if (dist == 2) v = float((rng()%1000)/1000.0)*scale; // ramp-ish
            else v = du(rng)*0.25f;
        }
        for (float& v : w) v = du(rng)*0.5f*scale;
        for (float& v : b) v = du(rng)*0.1f;
        char tag[200];
        std::snprintf(tag, sizeof(tag), "it%d N%d K%d %dx%d k%dx%d s%d%d d%d%d p%d,%d,%d,%d t%d dist%d",
                      it,N,K,H,W,KH,KW,SH,SW,DH,DW,PT,PB,PL,PR,threads,dist);
        check(tag, cp, x, w, b, scale);
    }

    // Explicit empty batch stress.
    {
        conv2d_params_t cp{}; cp.batch=0; cp.channels_in=1; cp.channels_out=3;
        cp.height=8; cp.width=8; cp.kernel_h=3; cp.kernel_w=3;
        cp.stride_h=cp.stride_w=1; cp.dilation_h=cp.dilation_w=1;
        cp.pad_top=cp.pad_bottom=cp.pad_left=cp.pad_right=1;
        auto st = conv2d_forward_f32(&cp, nullptr, nullptr, nullptr, nullptr);
        if (st != CONV2D_OK) { ++failures; printf("empty batch status %d\n", st); }
        ++cases;
    }

    printf("STRESS cases=%d failures=%d global_worst=%.3e at %s\n",
           cases, failures, global_worst, worst_desc.c_str());
    return failures ? 1 : 0;
}
