// Small interactive-free demo / manual probe for the paged index.
#include "paged_index.hpp"

#include <cstdio>
#include <cstdlib>
#include <string>

using namespace pi;

namespace {

std::string arg(int argc, char** argv, const std::string& key,
                const std::string& def) {
    for (int i = 1; i < argc; ++i)
        if (key == argv[i] && i + 1 < argc) return argv[i + 1];
    return def;
}

int demo(uint32_t cap, uint64_t n) {
    PagedIndex idx(Config{cap});
    std::printf("paged-index demo: capacity=%u entries=%llu\n", cap,
                (unsigned long long)n);
    for (uint64_t i = 0; i < n; ++i) idx.put(i * 7 + 3, test_value(i));
    std::string report;
    if (!idx.verify(&report)) {
        std::printf("verify failed: %s\n", report.c_str());
        return 1;
    }
    std::printf("verify: %s\n", report.c_str());

    const auto range = idx.scan(100, 1000);
    std::printf("scan [100,1000] -> %zu entries, first=", range.size());
    if (!range.empty()) std::printf("(%llu,%llu)",
                                    (unsigned long long)range.front().key,
                                    (unsigned long long)range.front().value);
    std::printf(" last=");
    if (!range.empty()) std::printf("(%llu,%llu)",
                                   (unsigned long long)range.back().key,
                                   (unsigned long long)range.back().value);
    std::printf("\n");

    uint64_t removed = 0;
    for (uint64_t i = 0; i < n; i += 2) {
        if (idx.erase(i * 7 + 3)) ++removed;
    }
    std::printf("removed %llu keys; size=%zu\n", (unsigned long long)removed,
                idx.size());
    if (!idx.verify(&report)) {
        std::printf("verify after deletes failed: %s\n", report.c_str());
        return 1;
    }
    std::printf("verify after deletes: %s\n", report.c_str());
    const Stats s = idx.stats();
    std::printf("resource peak ratio=%.3fx peak_index=%llu B net_peak=%llu B\n",
                s.peak_resource_ratio,
                (unsigned long long)s.peak_index_bytes,
                (unsigned long long)s.peak_net_data_bytes);
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    const std::string cmd = argc > 1 ? argv[1] : "demo";
    if (cmd == "version") {
        std::printf("paged-index 1.0.0 (C++17)\n");
        return 0;
    }
    if (cmd == "demo") {
        const uint32_t cap = static_cast<uint32_t>(
            std::strtoul(arg(argc, argv, "--cap", "4").c_str(), nullptr, 10));
        const uint64_t n = static_cast<uint64_t>(
            std::strtoull(arg(argc, argv, "--n", "20000").c_str(), nullptr, 10));
        return demo(cap < 2 ? 4 : cap, n);
    }
    std::printf("usage: %s [version | demo [--cap N] [--n N]]\n", argv[0]);
    return 2;
}
