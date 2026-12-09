#include "segmented_scan/segmented_scan.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace {

using clock_type = std::chrono::steady_clock;
using segmented_scan::ScanOptions;

struct Config {
    std::size_t elements = 1 << 20;
    std::size_t segments = 256;
    std::string dtype = "float64";
    std::string layout = "balanced";
    unsigned warmup = 7;
    unsigned repeats = 31;
    unsigned threads = 8;
    double min_speedup = 0.0;
    bool json = false;
    std::string json_out;
};

struct BenchResult {
    std::string dtype;
    std::string layout;
    std::size_t elements = 0;
    std::size_t segments = 0;
    std::size_t empty_segments = 0;
    unsigned threads_used = 1;
    double reference_median_ns = 0.0;
    double fast_median_ns = 0.0;
    double reference_best_ns = 0.0;
    double fast_best_ns = 0.0;
    double reference_elements_per_second = 0.0;
    double fast_elements_per_second = 0.0;
    double speedup_median = 0.0;
    double speedup_best = 0.0;
    std::size_t io_bytes = 0;
    std::size_t workspace_bytes = 0;
    double workspace_ratio = 0.0;
    std::uint64_t checksum = 0;
    bool correct = false;
    std::string error;
};

std::uint64_t splitmix64(std::uint64_t& state) {
    state += 0x9e3779b97f4a7c15ULL;
    std::uint64_t value = state;
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
    return value ^ (value >> 31);
}

std::vector<std::size_t> make_lengths(std::size_t total,
                                      std::size_t segment_count,
                                      std::uint64_t seed) {
    std::uint64_t state = seed;
    std::vector<std::size_t> lengths(segment_count, 0);
    std::size_t remaining = total;
    for (std::size_t segment = 0; segment + 1 < segment_count; ++segment) {
        const std::size_t remaining_segments = segment_count - segment;
        const std::size_t average = remaining / remaining_segments;
        const std::size_t upper =
            std::min(remaining, average * 4 + splitmix64(state) % 64);
        lengths[segment] = splitmix64(state) % (upper + 1);
        remaining -= lengths[segment];
    }
    lengths.back() = remaining;
    return lengths;
}

std::vector<std::size_t> make_balanced_lengths(std::size_t total,
                                                std::size_t segment_count) {
    const std::size_t base = total / segment_count;
    std::vector<std::size_t> lengths(segment_count, base);
    long long pattern_deviation = 0;
    for (std::size_t index = 0; index < segment_count; ++index) {
        const int wave = static_cast<int>(index % 7) - 3;
        lengths[index] = static_cast<std::size_t>(
            static_cast<long long>(base) + wave);
        pattern_deviation += wave;
    }
    const long long remainder = static_cast<long long>(total - base * segment_count);
    const long long correction = remainder - pattern_deviation;
    lengths.back() = static_cast<std::size_t>(
        static_cast<long long>(lengths.back()) + correction);
    return lengths;
}

std::vector<std::size_t> make_offsets(const std::vector<std::size_t>& lengths) {
    std::vector<std::size_t> offsets(lengths.size() + 1, 0);
    for (std::size_t index = 0; index < lengths.size(); ++index) {
        offsets[index + 1] = offsets[index] + lengths[index];
    }
    return offsets;
}

template <class Type>
Type make_value(std::uint64_t& state) {
    const std::uint64_t random = splitmix64(state);
    if constexpr (std::is_floating_point_v<Type>) {
        const double unit = static_cast<double>(random >> 11) /
                            static_cast<double>(1ULL << 53);
        return static_cast<Type>((unit * 2.0 - 1.0) * 1000.0);
    } else {
        Type value;
        std::memcpy(&value, &random, sizeof(Type));
        return value;
    }
}

template <class Type>
std::vector<Type> make_values(std::size_t count, std::uint64_t seed) {
    std::uint64_t state = seed;
    std::vector<Type> values(count);
    for (Type& value : values) {
        value = make_value<Type>(state);
    }
    return values;
}

double median_ns(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

double best_ns(const std::vector<double>& values) {
    return *std::min_element(values.begin(), values.end());
}

std::uint64_t fnv1a_bytes(const void* data, std::size_t bytes) {
    const unsigned char* bytes_data = static_cast<const unsigned char*>(data);
    std::uint64_t hash = 1469598103934665603ULL;
    for (std::size_t index = 0; index < bytes; ++index) {
        hash ^= bytes_data[index];
        hash *= 1099511628211ULL;
    }
    return hash;
}

bool bit_vectors_equal(const void* left, const void* right, std::size_t bytes) {
    return std::memcmp(left, right, bytes) == 0;
}

template <class Type>
BenchResult run_benchmark(const Config& config, const std::string& dtype_name) {
    BenchResult result;
    result.dtype = dtype_name;
    result.layout = config.layout;
    result.elements = config.elements;
    result.segments = config.segments;
    result.io_bytes = config.elements * sizeof(Type) * 2;

    std::vector<std::size_t> lengths;
    if (config.layout == "mixed") {
        lengths = make_lengths(config.elements, config.segments,
                               0x5eed1234ULL + sizeof(Type));
    } else if (config.layout == "balanced") {
        lengths = make_balanced_lengths(config.elements, config.segments);
    } else {
        throw std::runtime_error("layout must be balanced or mixed");
    }
    const std::vector<std::size_t> offsets = make_offsets(lengths);
    result.empty_segments = static_cast<std::size_t>(
        std::count(lengths.begin(), lengths.end(), 0));

    const std::vector<Type> input =
        make_values<Type>(config.elements, 0xc0ffeeULL + sizeof(Type) * 17);
    std::vector<Type> reference_output(config.elements);
    std::vector<Type> fast_output(config.elements);

    segmented_scan::scan_segments_reference<Type, Type>(
            input.data(), reference_output.data(), input.size(),
            offsets.data(), offsets.size());

    ScanOptions fast_options;
    fast_options.thread_count = config.threads;
    fast_options.parallel = true;
    segmented_scan::ScanReport fast_report = segmented_scan::scan_segments<Type, Type>(
        input.data(), fast_output.data(), input.size(),
        offsets.data(), offsets.size(), fast_options);

    result.correct = bit_vectors_equal(reference_output.data(), fast_output.data(),
                                       config.elements * sizeof(Type));
    result.threads_used = fast_report.threads_used;
    result.workspace_bytes = fast_report.explicit_workspace_bytes;
    result.workspace_ratio =
        static_cast<double>(result.workspace_bytes) /
        static_cast<double>(result.io_bytes);
    result.checksum = fnv1a_bytes(fast_output.data(),
                                   config.elements * sizeof(Type));

    if (!result.correct) {
        result.error = "fast output differs from serial reference";
        return result;
    }

    auto run_reference = [&]() {
        segmented_scan::scan_segments_reference<Type, Type>(
            input.data(), reference_output.data(), input.size(),
            offsets.data(), offsets.size());
    };
    auto run_fast = [&]() {
        segmented_scan::scan_segments<Type, Type>(
            input.data(), fast_output.data(), input.size(),
            offsets.data(), offsets.size(), fast_options);
    };

    for (unsigned warmup = 0; warmup < config.warmup; ++warmup) {
        run_reference();
        run_fast();
    }

    std::vector<double> reference_times;
    std::vector<double> fast_times;
    reference_times.reserve(config.repeats);
    fast_times.reserve(config.repeats);

    for (unsigned repeat = 0; repeat < config.repeats; ++repeat) {
        auto reference_start = clock_type::now();
        run_reference();
        auto reference_end = clock_type::now();
        reference_times.push_back(
            std::chrono::duration<double, std::nano>(reference_end - reference_start)
                .count());
    }

    for (unsigned repeat = 0; repeat < config.repeats; ++repeat) {
        auto fast_start = clock_type::now();
        run_fast();
        auto fast_end = clock_type::now();
        fast_times.push_back(
            std::chrono::duration<double, std::nano>(fast_end - fast_start).count());
    }

    result.reference_median_ns = median_ns(reference_times);
    result.fast_median_ns = median_ns(fast_times);
    result.reference_best_ns = best_ns(reference_times);
    result.fast_best_ns = best_ns(fast_times);
    result.reference_elements_per_second =
        static_cast<double>(config.elements) /
        (result.reference_median_ns / 1.0e9);
    result.fast_elements_per_second =
        static_cast<double>(config.elements) /
        (result.fast_median_ns / 1.0e9);
    result.speedup_median =
        result.reference_median_ns / result.fast_median_ns;
    result.speedup_best = result.reference_best_ns / result.fast_best_ns;
    return result;
}

std::string format_double(double value) {
    std::ostringstream stream;
    stream << std::fixed << std::setprecision(3) << value;
    return stream.str();
}

std::string to_json(const BenchResult& result) {
    std::ostringstream json;
    json << "{\n";
    json << "  \"dtype\": \"" << result.dtype << "\",\n";
    json << "  \"layout\": \"" << result.layout << "\",\n";
    json << "  \"elements\": " << result.elements << ",\n";
    json << "  \"segments\": " << result.segments << ",\n";
    json << "  \"empty_segments\": " << result.empty_segments << ",\n";
    json << "  \"threads_used\": " << result.threads_used << ",\n";
    json << "  \"correct_vs_reference\": " << (result.correct ? "true" : "false") << ",\n";
    json << "  \"reference_median_ns\": " << result.reference_median_ns << ",\n";
    json << "  \"fast_median_ns\": " << result.fast_median_ns << ",\n";
    json << "  \"reference_best_ns\": " << result.reference_best_ns << ",\n";
    json << "  \"fast_best_ns\": " << result.fast_best_ns << ",\n";
    json << "  \"reference_elements_per_second\": " << result.reference_elements_per_second
         << ",\n";
    json << "  \"fast_elements_per_second\": " << result.fast_elements_per_second << ",\n";
    json << "  \"speedup_median\": " << result.speedup_median << ",\n";
    json << "  \"speedup_best\": " << result.speedup_best << ",\n";
    json << "  \"io_bytes\": " << result.io_bytes << ",\n";
    json << "  \"explicit_workspace_bytes\": " << result.workspace_bytes << ",\n";
    json << "  \"workspace_ratio_to_io\": " << result.workspace_ratio << ",\n";
    json << "  \"checksum\": \"" << std::hex << result.checksum << std::dec << "\",\n";
    json << "  \"error\": \"" << result.error << "\"\n";
    json << "}\n";
    return json.str();
}

void print_human(const BenchResult& result) {
    std::cout << "Segmented cumulative scan benchmark\n";
    std::cout << "  dtype:            " << result.dtype << '\n';
    std::cout << "  layout:           " << result.layout << '\n';
    std::cout << "  elements:         " << result.elements << '\n';
    std::cout << "  segments:         " << result.segments
              << " (empty " << result.empty_segments << ")\n";
    std::cout << "  threads:          " << result.threads_used << '\n';
    std::cout << "  reference median: " << format_double(result.reference_median_ns / 1.0e6)
              << " ms (" << format_double(result.reference_elements_per_second / 1.0e6)
              << " M elements/s)\n";
    std::cout << "  fast median:      " << format_double(result.fast_median_ns / 1.0e6)
              << " ms (" << format_double(result.fast_elements_per_second / 1.0e6)
              << " M elements/s)\n";
    std::cout << "  speedup median:   " << format_double(result.speedup_median) << "x\n";
    std::cout << "  speedup best:      " << format_double(result.speedup_best) << "x\n";
    std::cout << "  workspace/I-O:     " << format_double(result.workspace_ratio * 100.0)
              << "% (" << result.workspace_bytes << " explicit bytes)\n";
    std::cout << "  bitwise correct:  " << (result.correct ? "yes" : "no") << '\n';
    std::cout << "  checksum:         " << std::hex << result.checksum << std::dec << '\n';
    if (!result.error.empty()) {
        std::cout << "  error:            " << result.error << '\n';
    }
}

void print_usage(const char* program) {
    std::cout << "Usage: " << program << " [options]\n"
              << "  --elements N          Number of flat elements (default 1048576)\n"
              << "  --segments N          Number of segments (default 256)\n"
              << "  --dtype TYPE          int8|uint8|int16|uint16|int32|uint32|int64|"
                 "uint64|float32|float64 (default float64)\n"
              << "  --layout NAME         balanced or mixed segment lengths (default balanced)\n"
              << "  --warmup N            Warmup iterations (default 7)\n"
              << "  --repeats N           Timed iterations (default 31)\n"
              << "  --threads N           Worker threads; 0 means hardware default (default 8)\n"
              << "  --min-speedup X       Exit nonzero if median speedup is below X\n"
              << "  --json                Print machine-readable JSON to stdout\n"
              << "  --json-out PATH       Write machine-readable JSON to PATH\n"
              << "  -h, --help            Show this help\n";
}

bool parse_args(int argc, char** argv, Config& config) {
    for (int index = 1; index < argc; ++index) {
        const std::string argument = argv[index];
        auto require_value = [&](const std::string& name) -> std::string {
            if (index + 1 >= argc) {
                throw std::runtime_error("missing value for " + name);
            }
            return argv[++index];
        };
        try {
            if (argument == "-h" || argument == "--help") {
                print_usage(argv[0]);
                std::exit(0);
            } else if (argument == "--elements") {
                config.elements = std::stoull(require_value(argument));
            } else if (argument == "--segments") {
                config.segments = std::stoull(require_value(argument));
            } else if (argument == "--dtype") {
                config.dtype = require_value(argument);
            } else if (argument == "--layout") {
                config.layout = require_value(argument);
            } else if (argument == "--warmup") {
                config.warmup = static_cast<unsigned>(std::stoul(require_value(argument)));
            } else if (argument == "--repeats") {
                config.repeats = static_cast<unsigned>(std::stoul(require_value(argument)));
            } else if (argument == "--threads") {
                config.threads = static_cast<unsigned>(std::stoul(require_value(argument)));
            } else if (argument == "--min-speedup") {
                config.min_speedup = std::stod(require_value(argument));
            } else if (argument == "--json") {
                config.json = true;
            } else if (argument == "--json-out") {
                config.json_out = require_value(argument);
            } else {
                std::cerr << "Unknown argument: " << argument << '\n';
                return false;
            }
        } catch (const std::exception& error) {
            std::cerr << "Invalid argument " << argument << ": " << error.what() << '\n';
            return false;
        }
    }
    if (config.elements == 0 || config.segments == 0 || config.repeats == 0) {
        std::cerr << "elements, segments and repeats must be positive\n";
        return false;
    }
    if (config.segments > config.elements) {
        std::cerr << "segments must not exceed elements for the benchmark layout\n";
        return false;
    }
    if (config.layout != "balanced" && config.layout != "mixed") {
        std::cerr << "layout must be balanced or mixed\n";
        return false;
    }
    return true;
}

int dispatch_dtype(const Config& config) {
    const std::string& dtype = config.dtype;
    BenchResult result;
    if (dtype == "int8") result = run_benchmark<int8_t>(config, dtype);
    else if (dtype == "uint8") result = run_benchmark<uint8_t>(config, dtype);
    else if (dtype == "int16") result = run_benchmark<int16_t>(config, dtype);
    else if (dtype == "uint16") result = run_benchmark<uint16_t>(config, dtype);
    else if (dtype == "int32") result = run_benchmark<int32_t>(config, dtype);
    else if (dtype == "uint32") result = run_benchmark<uint32_t>(config, dtype);
    else if (dtype == "int64") result = run_benchmark<int64_t>(config, dtype);
    else if (dtype == "uint64") result = run_benchmark<uint64_t>(config, dtype);
    else if (dtype == "float32") result = run_benchmark<float>(config, dtype);
    else if (dtype == "float64") result = run_benchmark<double>(config, dtype);
    else {
        std::cerr << "Unsupported dtype: " << dtype << '\n';
        return 4;
    }

    const std::string json = to_json(result);
    if (!config.json_out.empty()) {
        std::ofstream output(config.json_out);
        if (!output) {
            std::cerr << "Cannot write JSON report: " << config.json_out << '\n';
            return 5;
        }
        output << json;
    }
    if (config.json) {
        std::cout << json;
    } else {
        print_human(result);
    }

    if (!result.correct) {
        std::cerr << "BENCHMARK_FAILED: correctness mismatch\n";
        return 2;
    }
    if (config.min_speedup > 0.0 && result.speedup_median < config.min_speedup) {
        std::cerr << "BENCHMARK_FAILED: median speedup " << result.speedup_median
                  << " is below required " << config.min_speedup << "x\n";
        return 3;
    }
    if (result.workspace_ratio >= 0.30) {
        std::cerr << "BENCHMARK_FAILED: workspace/I-O ratio "
                  << result.workspace_ratio << " is not below 0.30\n";
        return 6;
    }
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    Config config;
    if (!parse_args(argc, argv, config)) {
        print_usage(argv[0]);
        return 1;
    }
    return dispatch_dtype(config);
}
