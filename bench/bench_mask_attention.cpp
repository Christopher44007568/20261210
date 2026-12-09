#include "maskattn/mask_attention.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <string>
#include <sys/resource.h>
#include <vector>

namespace {

struct BenchConfig {
    std::string mode = "compare";
    int batch = 4;
    int heads = 8;
    int query_max = 256;
    int key_max = 2048;
    int head_dim = 64;
    int key_block = 64;
    int threads = 1;
    int warmup = 3;
    int runs = 11;
    std::string json_path;
    bool assert_gates = false;
};

std::uint64_t splitmix64(std::uint64_t& state) {
    std::uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

std::vector<float> make_input(std::size_t count, std::uint64_t seed) {
    std::vector<float> values(count);
    std::uint64_t state = seed;
    for (float& value : values) {
        const float unit = static_cast<float>(splitmix64(state) >> 11) /
                            static_cast<float>(1ULL << 53);
        value = -1.0f + 2.0f * unit;
    }
    return values;
}

double seconds_now() {
    using clock = std::chrono::steady_clock;
    return std::chrono::duration<double>(clock::now().time_since_epoch()).count();
}

long max_rss_kib() {
    struct rusage usage {};
    getrusage(RUSAGE_SELF, &usage);
    return usage.ru_maxrss;
}

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    const std::size_t middle = values.size() / 2;
    if (values.size() % 2 != 0) {
        return values[middle];
    }
    return 0.5 * (values[middle - 1] + values[middle]);
}

struct ModeReport {
    std::string name;
    bool ok = false;
    std::string message;
    double median_seconds = 0.0;
    double min_seconds = 0.0;
    double max_seconds = 0.0;
    std::vector<double> samples;
    std::size_t output_elements = 0;
    std::size_t counted_peak_bytes = 0;
    std::size_t intermediate_bytes = 0;
    std::size_t scratch_peak_bytes = 0;
    std::size_t valid_rows = 0;
    std::size_t all_masked_rows = 0;
    long max_rss_kib = 0;
    double score_elements_per_second = 0.0;
    double gflops = 0.0;
};

ModeReport run_mode(const std::string& name, maskattn::Method method,
                    const BenchConfig& config, const std::vector<float>& q,
                    const std::vector<float>& k) {
    ModeReport report;
    report.name = name;

    maskattn::Options options;
    options.batch = config.batch;
    options.heads = config.heads;
    options.query_max = config.query_max;
    options.key_max = config.key_max;
    options.head_dim = config.head_dim;
    options.key_block = config.key_block;
    options.threads = config.threads;

    const std::size_t output_elements =
        static_cast<std::size_t>(config.batch) * config.heads *
        config.query_max * config.key_max;
    std::vector<float> weights(output_elements, 0.0f);
    report.output_elements = output_elements;

    auto invoke = [&]() {
        return maskattn::computeWeightsFloat(options, q.data(), k.data(), weights.data(),
                                             method);
    };

    for (int warmup = 0; warmup < config.warmup; ++warmup) {
        const maskattn::Result result = invoke();
        if (!result.ok) {
            report.message = result.message;
            return report;
        }
    }

    std::vector<double> samples;
    samples.reserve(static_cast<std::size_t>(config.runs));
    maskattn::Result last;
    for (int run = 0; run < config.runs; ++run) {
        const double start = seconds_now();
        last = invoke();
        const double finish = seconds_now();
        if (!last.ok) {
            report.message = last.message;
            return report;
        }
        samples.push_back(finish - start);
    }

    report.ok = true;
    report.samples = samples;
    report.median_seconds = median(samples);
    report.min_seconds = *std::min_element(samples.begin(), samples.end());
    report.max_seconds = *std::max_element(samples.begin(), samples.end());
    report.counted_peak_bytes = last.memory.counted_peak_bytes;
    report.intermediate_bytes = last.memory.intermediate_bytes;
    report.scratch_peak_bytes = last.memory.scratch_peak_bytes;
    report.valid_rows = last.valid_query_rows;
    report.all_masked_rows = last.all_masked_rows;
    report.max_rss_kib = max_rss_kib();
    report.score_elements_per_second =
        static_cast<double>(output_elements) / report.median_seconds;
    report.gflops =
        2.0 * static_cast<double>(output_elements) * config.head_dim /
        report.median_seconds / 1.0e9;
    return report;
}

void print_report(const ModeReport& report) {
    std::cout << std::fixed << std::setprecision(6);
    std::cout << report.name << ": median=" << report.median_seconds * 1000.0 << " ms"
              << " min=" << report.min_seconds * 1000.0 << " ms"
              << " max=" << report.max_seconds * 1000.0 << " ms"
              << " scores/s=" << report.score_elements_per_second / 1.0e6 << " M"
              << " QK GFLOP/s=" << report.gflops
              << " peak=" << report.counted_peak_bytes / (1024.0 * 1024.0) << " MiB"
              << " rss=" << report.max_rss_kib / 1024 << " MiB\n";
}

std::string json_escape(const std::string& value) {
    std::string escaped;
    for (char c : value) {
        if (c == '"' || c == '\\') {
            escaped.push_back('\\');
            escaped.push_back(c);
        } else if (c == '\n') {
            escaped += "\\n";
        } else {
            escaped.push_back(c);
        }
    }
    return escaped;
}

void write_mode_json(std::ostream& out, const ModeReport& report) {
    out << "    {\n";
    out << "      \"name\": \"" << json_escape(report.name) << "\",\n";
    out << "      \"ok\": " << (report.ok ? "true" : "false") << ",\n";
    out << "      \"message\": \"" << json_escape(report.message) << "\",\n";
    out << "      \"median_seconds\": " << report.median_seconds << ",\n";
    out << "      \"min_seconds\": " << report.min_seconds << ",\n";
    out << "      \"max_seconds\": " << report.max_seconds << ",\n";
    out << "      \"samples_seconds\": [";
    for (std::size_t i = 0; i < report.samples.size(); ++i) {
        if (i) out << ", ";
        out << report.samples[i];
    }
    out << "],\n";
    out << "      \"output_elements\": " << report.output_elements << ",\n";
    out << "      \"counted_peak_bytes\": " << report.counted_peak_bytes << ",\n";
    out << "      \"intermediate_bytes\": " << report.intermediate_bytes << ",\n";
    out << "      \"scratch_peak_bytes\": " << report.scratch_peak_bytes << ",\n";
    out << "      \"max_rss_kib\": " << report.max_rss_kib << ",\n";
    out << "      \"score_elements_per_second\": " << report.score_elements_per_second << ",\n";
    out << "      \"qk_gflops\": " << report.gflops << "\n";
    out << "    }";
}

std::string get_argument(int argc, char** argv, const std::string& name,
                          const std::string& fallback) {
    const std::string prefix = "--" + name + "=";
    for (int i = 1; i < argc; ++i) {
        const std::string argument = argv[i];
        if (argument.rfind(prefix, 0) == 0) {
            return argument.substr(prefix.size());
        }
        if (argument == "--" + name && i + 1 < argc) {
            return argv[++i];
        }
    }
    return fallback;
}

int get_int_argument(int argc, char** argv, const std::string& name, int fallback) {
    return std::atoi(get_argument(argc, argv, name, std::to_string(fallback)).c_str());
}

}  // namespace

int main(int argc, char** argv) {
    BenchConfig config;
    config.mode = get_argument(argc, argv, "mode", config.mode);
    config.batch = get_int_argument(argc, argv, "batch", config.batch);
    config.heads = get_int_argument(argc, argv, "heads", config.heads);
    config.query_max = get_int_argument(argc, argv, "query", config.query_max);
    config.key_max = get_int_argument(argc, argv, "key", config.key_max);
    config.head_dim = get_int_argument(argc, argv, "dim", config.head_dim);
    config.key_block = get_int_argument(argc, argv, "block", config.key_block);
    config.threads = get_int_argument(argc, argv, "threads", config.threads);
    config.warmup = get_int_argument(argc, argv, "warmup", config.warmup);
    config.runs = get_int_argument(argc, argv, "runs", config.runs);
    config.json_path = get_argument(argc, argv, "json", "");
    config.assert_gates = get_argument(argc, argv, "assert-gates", "0") == "1";

    const std::size_t q_elements =
        static_cast<std::size_t>(config.batch) * config.heads *
        config.query_max * config.head_dim;
    const std::size_t k_elements =
        static_cast<std::size_t>(config.batch) * config.heads *
        config.key_max * config.head_dim;
    const std::vector<float> q = make_input(q_elements, 0x4d41534b4154544eULL);
    const std::vector<float> k = make_input(k_elements, 0x4b45594154544e31ULL);

    std::vector<ModeReport> reports;
    if (config.mode == "tiled" || config.mode == "compare") {
        reports.push_back(run_mode("tiled_online", maskattn::Method::TiledOnline, config, q, k));
        print_report(reports.back());
        if (!reports.back().ok) return 1;
    }
    if (config.mode == "full" || config.mode == "compare") {
        reports.push_back(run_mode("full_matrix", maskattn::Method::FullMatrix, config, q, k));
        print_report(reports.back());
        if (!reports.back().ok) return 1;
    }
    if (reports.empty()) {
        std::cerr << "unknown mode: " << config.mode << '\n';
        return 2;
    }

    double speedup = 0.0;
    double memory_ratio = 0.0;
    bool gates_ok = true;
    if (reports.size() == 2) {
        const ModeReport& tiled = reports.front();
        const ModeReport& full = reports.back();
        speedup = full.median_seconds / tiled.median_seconds;
        memory_ratio = static_cast<double>(tiled.counted_peak_bytes) /
                       static_cast<double>(full.counted_peak_bytes);
        std::cout << "speedup=" << std::fixed << std::setprecision(3) << speedup
                  << "x memory_peak_ratio=" << memory_ratio << '\n';
        gates_ok = speedup >= 3.0 && memory_ratio < 0.60;
        std::cout << "gates: speedup>=3x=" << (speedup >= 3.0 ? "pass" : "FAIL")
                  << " memory<60%=" << (memory_ratio < 0.60 ? "pass" : "FAIL") << '\n';
    }

    if (!config.json_path.empty()) {
        std::ofstream out(config.json_path);
        if (!out) {
            std::cerr << "cannot write " << config.json_path << '\n';
            return 2;
        }
        out << "{\n";
        out << "  \"version\": \"" << maskattn::version() << "\",\n";
        out << "  \"config\": {\n";
        out << "    \"mode\": \"" << json_escape(config.mode) << "\",\n";
        out << "    \"batch\": " << config.batch << ",\n";
        out << "    \"heads\": " << config.heads << ",\n";
        out << "    \"query_max\": " << config.query_max << ",\n";
        out << "    \"key_max\": " << config.key_max << ",\n";
        out << "    \"head_dim\": " << config.head_dim << ",\n";
        out << "    \"key_block\": " << config.key_block << ",\n";
        out << "    \"threads\": " << config.threads << ",\n";
        out << "    \"warmup\": " << config.warmup << ",\n";
        out << "    \"runs\": " << config.runs << "\n";
        out << "  },\n";
        out << "  \"reports\": [\n";
        for (std::size_t i = 0; i < reports.size(); ++i) {
            write_mode_json(out, reports[i]);
            out << (i + 1 == reports.size() ? "\n" : ",\n");
        }
        out << "  ],\n";
        out << "  \"speedup\": " << speedup << ",\n";
        out << "  \"memory_ratio\": " << memory_ratio << ",\n";
        out << "  \"gates_ok\": " << (gates_ok ? "true" : "false") << "\n";
        out << "}\n";
    }

    if (config.assert_gates && !gates_ok) {
        return 1;
    }
    return 0;
}
