#pragma once

#include "paged_index.hpp"

#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <vector>

namespace pi_test {

struct Rng {
    std::uint64_t state;
    explicit Rng(std::uint64_t seed = 0x123456789abcdef0ULL) : state(seed || 1) {}
    std::uint64_t next_u64() {
        std::uint64_t x = state;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        state = x;
        return x;
    }
    std::uint32_t next_u32() { return static_cast<std::uint32_t>(next_u64() >> 32); }
    std::uint32_t bounded(std::uint32_t n) { return n == 0 ? 0 : next_u32() % n; }
    std::uint64_t bounded_u64(std::uint64_t n) { return n == 0 ? 0 : next_u64() % n; }
};

inline std::uint64_t mix(std::uint64_t key) { return pi::test_value(key); }

inline bool verify_or_print(const pi::PagedIndex& idx, const char* tag) {
    std::string report;
    const bool ok = idx.verify(&report);
    if (!ok) {
        std::printf("    verify[%s] FAILED: %s\n", tag, report.c_str());
        std::printf("%s\n", idx.dump().c_str());
    }
    return ok;
}

inline bool same_entries(const std::vector<pi::Entry>& got,
                         const std::map<pi::Key, pi::Value>& ref,
                         const char* tag) {
    std::vector<pi::Entry> want;
    want.reserve(ref.size());
    for (const auto& [k, v] : ref) want.push_back({k, v});
    if (got.size() != want.size()) {
        std::printf("    [%s] size mismatch got=%zu want=%zu\n", tag, got.size(),
                    want.size());
        for (std::size_t i = 0; i < got.size() && i < 10; ++i)
            std::printf("      got[%zu]=%llu\n", i,
                        static_cast<unsigned long long>(got[i].key));
        for (std::size_t i = 0; i < want.size() && i < 10; ++i)
            std::printf("      want[%zu]=%llu\n", i,
                        static_cast<unsigned long long>(want[i].key));
        return false;
    }
    for (std::size_t i = 0; i < want.size(); ++i) {
        if (got[i].key != want[i].key || got[i].value != want[i].value) {
            std::printf("    [%s] entry mismatch at %zu: got=(%llu,%llu) "
                        "want=(%llu,%llu)\n",
                        tag, i,
                        static_cast<unsigned long long>(got[i].key),
                        static_cast<unsigned long long>(got[i].value),
                        static_cast<unsigned long long>(want[i].key),
                        static_cast<unsigned long long>(want[i].value));
            return false;
        }
    }
    return true;
}

inline bool check_scan_range(const pi::PagedIndex& idx,
                             const std::map<pi::Key, pi::Value>& ref,
                             pi::Key lo, pi::Key hi, const char* tag) {
    const auto got = idx.scan(lo, hi);
    std::vector<pi::Entry> want;
    for (auto it = ref.lower_bound(lo); it != ref.end() && it->first <= hi; ++it)
        want.push_back({it->first, it->second});
    if (got.size() != want.size()) {
        std::printf("    [%s] range [%llu,%llu] size got=%zu want=%zu\n", tag,
                    (unsigned long long)lo, (unsigned long long)hi, got.size(),
                    want.size());
        return false;
    }
    for (std::size_t i = 0; i < want.size(); ++i) {
        if (got[i].key != want[i].key || got[i].value != want[i].value) {
            std::printf("    [%s] range mismatch at %zu\n", tag, i);
            return false;
        }
    }
    for (std::size_t i = 1; i < got.size(); ++i) {
        if (got[i - 1].key >= got[i].key) {
            std::printf("    [%s] scan not strictly ordered at %zu\n", tag, i);
            return false;
        }
    }
    return true;
}

}  // namespace pi_test
