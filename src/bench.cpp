#include "frequent_candidates.hpp"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

uint64_t parse_u64(const char* text, uint64_t fallback) {
    if (text == nullptr) {
        return fallback;
    }
    return static_cast<uint64_t>(std::strtoull(text, nullptr, 10));
}

class Lcg {
public:
    explicit Lcg(uint64_t seed) : state_(seed) {}

    uint64_t next() {
        state_ = state_ * 6364136223846793005ULL + 1442695040888963407ULL;
        return state_;
    }

private:
    uint64_t state_;
};

std::vector<uint64_t> make_keys(uint64_t count, uint64_t domain, const std::string& workload,
                                uint64_t seed) {
    std::vector<uint64_t> keys(count);
    Lcg rng(seed);
    for (uint64_t index = 0; index < count; ++index) {
        if (workload == "zipf") {
            if (rng.next() % 100 < 80) {
                keys[index] = rng.next() % std::max<uint64_t>(1, std::min<uint64_t>(64, domain));
            } else {
                keys[index] = 64 + rng.next() % std::max<uint64_t>(1, domain - 64);
            }
        } else if (workload == "burst") {
            if (index % 100000 == 0) {
                keys[index] = 9'000'000'007ULL;
            } else {
                keys[index] = rng.next() % domain;
            }
        } else {
            keys[index] = rng.next() % domain;
        }
    }
    return keys;
}

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

}  // namespace

int main(int argc, char** argv) {
    uint64_t updates = 10'000'000;
    uint32_t slots = 512;
    uint64_t domain = 1'000'000;
    int rounds = 5;
    std::string workload = "uniform";
    bool json_output = false;

    for (int index = 1; index < argc; ++index) {
        std::string argument = argv[index];
        auto next = [&]() -> const char* {
            return index + 1 < argc ? argv[++index] : nullptr;
        };
        if (argument == "--n") {
            updates = parse_u64(next(), updates);
        } else if (argument == "--slots") {
            slots = static_cast<uint32_t>(parse_u64(next(), slots));
        } else if (argument == "--domain") {
            domain = parse_u64(next(), domain);
        } else if (argument == "--rounds") {
            rounds = static_cast<int>(parse_u64(next(), rounds));
        } else if (argument == "--workload") {
            const char* value = next();
            workload = value == nullptr ? workload : value;
        } else if (argument == "--json") {
            json_output = true;
        } else if (argument == "--help" || argument == "-h") {
            std::printf("usage: freq_bench [--n N] [--slots K] [--domain D] [--rounds R] "
                        "[--workload uniform|zipf|burst] [--json]\n");
            return 0;
        }
    }

    if (updates == 0 || slots == 0 || rounds <= 0) {
        std::fprintf(stderr, "invalid benchmark parameters\n");
        return 2;
    }

    const std::vector<uint64_t> keys = make_keys(updates, domain, workload, 20261210);
    std::vector<double> rates;
    uint32_t final_candidates = 0;
    uint64_t final_total = 0;
    uint64_t final_bound = 0;

    for (int round = 0; round < rounds; ++round) {
        fcs::MisraGriesSummary<uint64_t, fcs::SplitMix64Hash> summary(slots);
        const auto start = std::chrono::steady_clock::now();
        summary.add_batch(keys.data(), static_cast<size_t>(keys.size()));
        const auto finish = std::chrono::steady_clock::now();
        const double seconds = std::chrono::duration<double>(finish - start).count();
        rates.push_back(static_cast<double>(updates) / seconds);
        final_candidates = summary.candidate_count();
        final_total = summary.total_updates();
        final_bound = summary.error_bound();
    }

    const double median_rate = median(rates);
    if (json_output) {
        std::printf("{\"tool\":\"freq_bench\",\"workload\":\"%s\",\"updates\":%llu,"
                    "\"slots\":%u,\"domain\":%llu,\"rounds\":%d,\"rates\":[",
                    workload.c_str(), static_cast<unsigned long long>(updates), slots,
                    static_cast<unsigned long long>(domain), rounds);
        for (size_t index = 0; index < rates.size(); ++index) {
            if (index) {
                std::printf(",");
            }
            std::printf("%.3f", rates[index]);
        }
        std::printf("],\"median_rate\":%.3f,\"candidates\":%u,\"total\":%llu,"
                    "\"error_bound\":%llu}\n",
                    median_rate, final_candidates,
                    static_cast<unsigned long long>(final_total),
                    static_cast<unsigned long long>(final_bound));
    } else {
        std::printf("workload=%s n=%llu slots=%u domain=%llu median=%.0f updates/s",
                    workload.c_str(), static_cast<unsigned long long>(updates), slots,
                    static_cast<unsigned long long>(domain), median_rate);
        for (double rate : rates) {
            std::printf(" %.0f", rate);
        }
        std::printf("\n");
    }

    return median_rate >= 10'000'000.0 ? 0 : 3;
}
