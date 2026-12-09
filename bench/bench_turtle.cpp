#include "turtle_stream/turtle.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace turtle_stream;

namespace {

struct Args {
    std::size_t bytes = 256ULL * 1024 * 1024;
    std::size_t chunk = 64ULL * 1024;
    int runs = 5;
    std::string report;
    std::string sink = "count";
};

std::string generate_workload(std::size_t target_bytes) {
    std::string input;
    input.reserve(target_bytes + 4096);
    input += "@prefix ex: <http://bench.example/ns/> .\n";
    input += "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .\n";
    input += "@base <http://bench.example/base/> .\n";

    std::uint64_t index = 0;
    while (input.size() < target_bytes) {
        input += "ex:subject";
        input += std::to_string(index);
        input += " ex:predicate ";
        input += "ex:object";
        input += std::to_string(index);
        input += " ; ex:name \"value ";
        input += std::to_string(index);
        input += " with \\u00e9\"@en ; ex:number ";
        input += std::to_string(index % 1000000);
        input += " ; ex:ref <resource/";
        input += std::to_string(index);
        input += "> ; ex:list ( ex:a";
        input += std::to_string(index % 97);
        input += " \"b";
        input += std::to_string(index % 13);
        input += "\" ";
        input += std::to_string(index % 1000);
        input += " ) .\n";
        ++index;
    }
    return input;
}

std::uint64_t mix_string(std::uint64_t hash, const std::string& value) {
    for (unsigned char c : value) {
        hash ^= static_cast<std::uint64_t>(c);
        hash *= 1099511628211ULL;
    }
    return hash;
}

std::uint64_t mix_term(std::uint64_t hash, const Term& term) {
    hash = mix_string(hash, term.value);
    hash = mix_string(hash, term.language);
    hash = mix_string(hash, term.datatype);
    hash ^= static_cast<std::uint64_t>(term.kind);
    hash ^= term.blank.serial * 0x9E3779B97F4A7C15ULL;
    return hash;
}

long max_rss_kb() {
#ifdef __linux__
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0 || line.rfind("VmRSS:", 0) == 0) {
            const char* p = line.c_str() + line.find(':') + 1;
            while (*p == ' ' || *p == '\t') ++p;
            return std::strtol(p, nullptr, 10);
        }
    }
#endif
    return -1;
}

void print_usage() {
    std::cerr << "Usage: bench_turtle [--bytes N] [--chunk N] [--runs N] "
                 "[--report path.json]\n";
}

}  // namespace

int main(int argc, char** argv) {
    Args args;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto next_value = [&]() -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << arg << '\n';
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--bytes") args.bytes = std::strtoull(next_value().c_str(), nullptr, 10);
        else if (arg == "--chunk") args.chunk = std::strtoull(next_value().c_str(), nullptr, 10);
        else if (arg == "--runs") args.runs = std::atoi(next_value().c_str());
        else if (arg == "--report") args.report = next_value();
        else if (arg == "--sink") args.sink = next_value();
        else if (arg == "--help" || arg == "-h") {
            print_usage();
            return 0;
        } else {
            std::cerr << "unknown argument: " << arg << '\n';
            print_usage();
            return 2;
        }
    }
    if (args.bytes == 0 || args.chunk == 0 || args.runs <= 0) {
        std::cerr << "invalid benchmark arguments\n";
        return 2;
    }

    std::cout << "Generating " << args.bytes << " byte workload...\n";
    std::string input = generate_workload(args.bytes);
    std::cout << "Generated " << input.size() << " bytes\n";

    std::vector<double> seconds;
    std::vector<double> mb_per_second;
    std::vector<double> mb_decimal_per_second;
    std::uint64_t last_triples = 0;
    std::uint64_t last_checksum = 0;
    std::size_t peak_statement = 0;

    for (int run = 0; run < args.runs; ++run) {
        std::uint64_t triple_count = 0;
        std::uint64_t checksum = 0xcbf29ce484222325ULL;
        TripleSink sink;
        if (args.sink == "checksum") {
            sink = [&](const Triple& triple) {
                ++triple_count;
                checksum = mix_term(checksum, triple.subject);
                checksum = mix_term(checksum, triple.predicate);
                checksum = mix_term(checksum, triple.object);
            };
        } else if (args.sink == "count") {
            sink = [&](const Triple&) { ++triple_count; };
        } else if (args.sink == "empty") {
            // No callback; ParseContext skips the std::function call.
        } else {
            std::cerr << "unknown sink mode: " << args.sink << '\n';
            return 2;
        }
        StreamParser parser(Options{}, std::move(sink));

        auto start = std::chrono::steady_clock::now();
        std::size_t offset = 0;
        while (offset < input.size()) {
            std::size_t size = std::min(args.chunk, input.size() - offset);
            parser.feed(std::string_view(input.data() + offset, size));
            offset += size;
        }
        parser.finish();
        auto end = std::chrono::steady_clock::now();
        std::chrono::duration<double> elapsed = end - start;

        double mb = static_cast<double>(input.size()) / (1024.0 * 1024.0);
        double throughput = mb / elapsed.count();
        double decimal_mb = static_cast<double>(input.size()) / 1'000'000.0;
        double decimal_throughput = decimal_mb / elapsed.count();
        seconds.push_back(elapsed.count());
        mb_per_second.push_back(throughput);
        mb_decimal_per_second.push_back(decimal_throughput);
        last_triples = triple_count;
        last_checksum = checksum;
        peak_statement = std::max(peak_statement, parser.peak_statement_bytes());
        std::cout << "run " << run << ": " << elapsed.count() << " s, " << throughput
                  << " MiB/s, triples=" << triple_count << '\n';
    }

    std::vector<double> sorted = mb_per_second;
    std::sort(sorted.begin(), sorted.end());
    std::vector<double> sorted_decimal = mb_decimal_per_second;
    std::sort(sorted_decimal.begin(), sorted_decimal.end());
    double median = sorted[sorted.size() / 2];
    double best = sorted.back();
    double median_decimal = sorted_decimal[sorted_decimal.size() / 2];
    double best_decimal = sorted_decimal.back();
    constexpr double threshold_mb_per_second = 80.0;
    bool passed = median_decimal >= threshold_mb_per_second;
    long rss_kb = max_rss_kb();

    std::cout << "median=" << median << " MiB/s (" << median_decimal
              << " MB/s decimal), best=" << best << " MiB/s (" << best_decimal
              << " MB/s), threshold=" << threshold_mb_per_second
              << " MB/s decimal, passed=" << passed << '\n';
    std::cout << "triples=" << last_triples << " checksum="
              << std::hex << last_checksum << std::dec
              << " peak_statement_bytes=" << peak_statement << " max_rss_kb=" << rss_kb
              << '\n';

    if (!args.report.empty()) {
        std::ofstream report(args.report, std::ios::trunc);
        if (!report) {
            std::cerr << "cannot write report " << args.report << '\n';
            return 2;
        }
        report << "{\n";
        report << "  \"tool\": \"turtle-stream-bench\",\n";
        report << "  \"bytes\": " << input.size() << ",\n";
        report << "  \"chunk_bytes\": " << args.chunk << ",\n";
        report << "  \"runs\": " << args.runs << ",\n";
        report << "  \"threshold_mib_per_second\": "
               << (threshold_mb_per_second / 1.048576) << ",\n";
        report << "  \"median_mib_per_second\": " << median << ",\n";
        report << "  \"best_mib_per_second\": " << best << ",\n";
        report << "  \"threshold_mb_per_second_decimal\": "
               << threshold_mb_per_second << ",\n";
        report << "  \"median_mb_per_second_decimal\": " << median_decimal << ",\n";
        report << "  \"best_mb_per_second_decimal\": " << best_decimal << ",\n";
        report << "  \"passed\": " << (passed ? "true" : "false") << ",\n";
        report << "  \"triples\": " << last_triples << ",\n";
        report << "  \"checksum\": \"0x" << std::hex << last_checksum << std::dec
               << "\",\n";
        report << "  \"peak_statement_bytes\": " << peak_statement << ",\n";
        report << "  \"max_rss_kb\": " << rss_kb << ",\n";
        report << "  \"measurements\": [";
        for (std::size_t i = 0; i < seconds.size(); ++i) {
            if (i) report << ',';
            report << '{';
            report << "\"seconds\": " << seconds[i] << ", ";
            report << "\"mib_per_second\": " << mb_per_second[i] << ", ";
            report << "\"mb_per_second_decimal\": " << mb_decimal_per_second[i] << '}';
        }
        report << "]\n}\n";
    }

    return passed ? 0 : 1;
}
