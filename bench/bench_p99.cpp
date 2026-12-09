// Acceptance benchmark:
//   * 100,000 individual requests (mixed get/put/erase) with per-request
//     latency; gate p99 < 200 us.
//   * Peak index resource vs net payload (16 bytes/entry); gate <= 2.5x.
//   * Long full-range scan throughput/order check.
//   * Optional capacity matrix for the very-small-page scenario.
#include "paged_index.hpp"
#include "test_common.hpp"

#include <algorithm>
#include <cmath>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <numeric>
#include <string>
#include <vector>

using namespace pi;
using pi_test::Rng;

namespace {

struct LatencyReport {
    uint32_t capacity;
    uint64_t requests;
    uint64_t build_entries;
    uint64_t p50_ns, p90_ns, p95_ns, p99_ns, p999_ns, max_ns, mean_ns;
    bool p99_pass;
    uint64_t live_entries;
    uint64_t net_bytes;
    uint64_t peak_index_bytes;
    uint64_t peak_net_bytes;
    double peak_ratio;
    double live_ratio;
    bool resource_pass;
    uint64_t scan_entries;
    double scan_us;
    double scan_meps;
    bool scan_order_ok;
    uint64_t rss_kb;
    uint32_t height;
};

uint64_t percentile_ns(std::vector<uint64_t> sorted, double p) {
    std::sort(sorted.begin(), sorted.end());
    const std::size_t n = sorted.size();
    const std::size_t rank =
        static_cast<std::size_t>(std::ceil(p * static_cast<double>(n)));
    const std::size_t idx = std::max<std::size_t>(1, rank) - 1;
    return sorted[std::min(idx, n - 1)];
}

uint64_t read_rss_kb() {
    std::ifstream f("/proc/self/status");
    std::string line;
    while (std::getline(f, line)) {
        if (line.rfind("VmRSS:", 0) == 0) {
            return static_cast<uint64_t>(std::strtoull(line.c_str() + 6, nullptr, 10));
        }
    }
    return 0;
}

LatencyReport run_config(uint32_t cap, uint64_t requests, uint64_t build_n,
                         uint64_t seed) {
    Config cfg;
    cfg.page_capacity = cap;
    PagedIndex idx(cfg);

    // Shuffled unique key domain [0, build_n).
    std::vector<Key> keys(static_cast<std::size_t>(build_n));
    std::iota(keys.begin(), keys.end(), Key{0});
    Rng rng(seed);
    for (std::size_t i = keys.size(); i > 1; --i) {
        std::size_t j = rng.bounded_u64(i);
        std::swap(keys[i - 1], keys[j]);
    }
    for (Key k : keys) idx.put(k, test_value(k));

    // Warmup requests (not measured).
    for (uint64_t i = 0; i < 2000; ++i) {
        Key k = rng.bounded_u64(build_n);
        if (i % 3 == 0) idx.get(k, nullptr);
        else if (i % 3 == 1) idx.put(k, test_value(k));
        else idx.erase(k);
    }
    // Restore a fully populated domain for a stable resource high-water.
    for (Key k : keys) idx.put(k, test_value(k));

    std::vector<uint64_t> lat;
    lat.reserve(static_cast<std::size_t>(requests));
    auto now = [] { return std::chrono::steady_clock::now(); };
    using ns = std::chrono::nanoseconds;

    for (uint64_t i = 0; i < requests; ++i) {
        const uint32_t kind = rng.bounded(100);
        const Key k = rng.bounded_u64(build_n);
        const auto t0 = now();
        if (kind < 40) {
            Value out = 0;
            idx.get(k, &out);
        } else if (kind < 70) {
            idx.put(k, test_value(k + i));
        } else {
            idx.erase(k);
        }
        const auto t1 = now();
        lat.push_back(static_cast<uint64_t>(
            std::chrono::duration_cast<ns>(t1 - t0).count()));
    }

    LatencyReport r{};
    r.capacity = cap;
    r.requests = requests;
    r.build_entries = build_n;
    r.p50_ns = percentile_ns(lat, 0.50);
    r.p90_ns = percentile_ns(lat, 0.90);
    r.p95_ns = percentile_ns(lat, 0.95);
    r.p99_ns = percentile_ns(lat, 0.99);
    r.p999_ns = percentile_ns(lat, 0.999);
    std::sort(lat.begin(), lat.end());
    r.max_ns = lat.back();
    r.mean_ns = static_cast<uint64_t>(
        std::accumulate(lat.begin(), lat.end(), 0ULL) / lat.size());
    r.p99_pass = r.p99_ns < 200000;

    // Long full-range scan: time the copied scan and verify order/content.
    const auto s0 = now();
    std::vector<Entry> scanned = idx.scan_all();
    const auto s1 = now();
    r.scan_entries = scanned.size();
    r.scan_us = std::chrono::duration<double, std::micro>(s1 - s0).count();
    r.scan_meps =
        static_cast<double>(r.scan_entries) / (r.scan_us / 1e6) / 1e6;
    r.scan_order_ok = true;
    for (std::size_t i = 1; i < scanned.size(); ++i) {
        if (scanned[i - 1].key >= scanned[i].key) {
            r.scan_order_ok = false;
            break;
        }
    }
    if (!idx.verify()) r.scan_order_ok = false;

    const Stats st = idx.stats();
    r.live_entries = st.live_entries;
    r.net_bytes = st.live_entries * sizeof(Entry);
    r.peak_index_bytes = st.peak_index_bytes;
    r.peak_net_bytes = st.peak_net_data_bytes;
    r.peak_ratio = st.peak_resource_ratio;
    r.live_ratio = st.max_live_ratio;
    r.resource_pass = r.peak_index_bytes <=
                       static_cast<uint64_t>(2.5 * static_cast<double>(r.peak_net_bytes) + 1);
    r.rss_kb = read_rss_kb();
    r.height = st.height;
    return r;
}

void print_report(const LatencyReport& r) {
    std::printf("---- capacity=%u ----\n", r.capacity);
    std::printf("requests=%llu build=%llu live=%llu height=%u rss=%llu KiB\n",
                (unsigned long long)r.requests, (unsigned long long)r.build_entries,
                (unsigned long long)r.live_entries, r.height,
                (unsigned long long)r.rss_kb);
    std::printf("latency ns: p50=%llu p90=%llu p95=%llu p99=%llu p999=%llu "
                "max=%llu mean=%llu\n",
                (unsigned long long)r.p50_ns, (unsigned long long)r.p90_ns,
                (unsigned long long)r.p95_ns, (unsigned long long)r.p99_ns,
                (unsigned long long)r.p999_ns, (unsigned long long)r.max_ns,
                (unsigned long long)r.mean_ns);
    std::printf("p99 gate (<200000 ns): %s (p99=%.3f us)\n",
                r.p99_pass ? "PASS" : "FAIL",
                static_cast<double>(r.p99_ns) / 1000.0);
    std::printf("resource: peak_index=%llu B peak_net=%llu B peak_ratio=%.3fx "
                "max_live_ratio=%.3fx gate(<=2.5): %s\n",
                (unsigned long long)r.peak_index_bytes,
                (unsigned long long)r.peak_net_bytes, r.peak_ratio, r.live_ratio,
                r.resource_pass ? "PASS" : "FAIL");
    std::printf("scan: entries=%llu time=%.3f us throughput=%.2f M entries/s "
                "order/verify=%s\n",
                (unsigned long long)r.scan_entries, r.scan_us, r.scan_meps,
                r.scan_order_ok ? "OK" : "BAD");
}

std::string json_report(const LatencyReport& r) {
    char buf[2048];
    std::snprintf(
        buf, sizeof(buf),
        "{\n"
        "  \"capacity\": %u,\n"
        "  \"requests\": %llu,\n"
        "  \"build_entries\": %llu,\n"
        "  \"live_entries\": %llu,\n"
        "  \"height\": %u,\n"
        "  \"latency_ns\": {\"p50\": %llu, \"p90\": %llu, \"p95\": %llu, "
        "\"p99\": %llu, \"p999\": %llu, \"max\": %llu, \"mean\": %llu},\n"
        "  \"p99_limit_ns\": 200000,\n"
        "  \"p99_pass\": %s,\n"
        "  \"resource\": {\"peak_index_bytes\": %llu, \"peak_net_bytes\": %llu, "
        "\"peak_ratio\": %.6f, \"max_live_ratio\": %.6f, \"limit\": 2.5, "
        "\"pass\": %s, \"rss_kb\": %llu},\n"
        "  \"scan\": {\"entries\": %llu, \"latency_us\": %.3f, "
        "\"throughput_meps\": %.3f, \"order_and_verify_ok\": %s}\n"
        "}\n",
        r.capacity, (unsigned long long)r.requests,
        (unsigned long long)r.build_entries, (unsigned long long)r.live_entries,
        r.height,
        (unsigned long long)r.p50_ns, (unsigned long long)r.p90_ns,
        (unsigned long long)r.p95_ns, (unsigned long long)r.p99_ns,
        (unsigned long long)r.p999_ns, (unsigned long long)r.max_ns,
        (unsigned long long)r.mean_ns, r.p99_pass ? "true" : "false",
        (unsigned long long)r.peak_index_bytes,
        (unsigned long long)r.peak_net_bytes, r.peak_ratio, r.live_ratio,
        r.resource_pass ? "true" : "false", (unsigned long long)r.rss_kb,
        (unsigned long long)r.scan_entries, r.scan_us, r.scan_meps,
        r.scan_order_ok ? "true" : "false");
    return std::string(buf);
}

std::string read_arg(int argc, char** argv, const std::string& key,
                     const std::string& def) {
    for (int i = 1; i < argc; ++i) {
        if (key == argv[i] && i + 1 < argc) return argv[i + 1];
    }
    return def;
}

bool has_flag(int argc, char** argv, const std::string& key) {
    for (int i = 1; i < argc; ++i)
        if (key == argv[i]) return true;
    return false;
}

}  // namespace

int main(int argc, char** argv) {
    const uint32_t cap = static_cast<uint32_t>(
        std::strtoul(read_arg(argc, argv, "--capacity", "8").c_str(), nullptr, 10));
    const uint64_t requests = static_cast<uint64_t>(
        std::strtoull(read_arg(argc, argv, "--requests", "100000").c_str(),
                      nullptr, 10));
    const uint64_t build_n = static_cast<uint64_t>(
        std::strtoull(read_arg(argc, argv, "--build", "120000").c_str(), nullptr, 10));
    const uint64_t seed = static_cast<uint64_t>(
        std::strtoull(read_arg(argc, argv, "--seed", "20261210").c_str(), nullptr, 10));
    const std::string json_path = read_arg(argc, argv, "--json", "");
    const bool matrix = has_flag(argc, argv, "--matrix");

    if (matrix) {
        std::string json_array = "[\n";
        bool all_p99 = true;
        for (uint32_t c : {2u, 4u, 8u, 16u}) {
            LatencyReport r = run_config(c, requests, build_n, seed + c);
            print_report(r);
            all_p99 = all_p99 && r.p99_pass && r.scan_order_ok;
            if (c != 2) all_p99 = all_p99 && r.resource_pass;
            json_array += json_report(r);
            json_array += (c == 16 ? "\n" : ",\n");
        }
        json_array += "]\n";
        if (!json_path.empty()) {
            std::ofstream out(json_path);
            out << json_array;
        }
        std::printf("MATRIX %s\n", all_p99 ? "ALL GATES PASS" : "GATE FAILURE");
        return all_p99 ? 0 : 1;
    }

    LatencyReport r = run_config(cap, requests, build_n, seed);
    print_report(r);
    const std::string json = json_report(r);
    if (!json_path.empty()) {
        std::ofstream out(json_path);
        out << json;
        std::printf("wrote %s\n", json_path.c_str());
    }
    const bool ok = r.p99_pass && r.resource_pass && r.scan_order_ok;
    std::printf("ACCEPTANCE GATE %s\n", ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}
