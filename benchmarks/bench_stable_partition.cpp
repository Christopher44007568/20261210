#include "stable_partition/stable_partition.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>
#include <type_traits>
#include <sys/resource.h>
#include <sys/utsname.h>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;
using stable_partition::Options;
using stable_partition::StablePartitionKernel;

enum class RecordKind : std::uint8_t { U64, R16, R32 };
enum class PredicateKind : std::uint8_t { Cheap, Mix, Heavy };

struct Config {
    std::string workload = "r32-heavy";
    std::size_t n = 0;
    unsigned threads = 0;
    std::size_t block_records = stable_partition::kDefaultBlockRecords;
    int warmup = 2;
    int rounds = 7;
    double required_speedup = 5.0;
    std::uint64_t seed = 0x5170a137c0ffeeULL;
    std::string json_path = "artifacts/benchmark-report.json";
};

struct Outcome {
    std::string workload;
    RecordKind record_kind;
    PredicateKind predicate_kind;
    std::size_t n = 0;
    std::size_t record_size = 0;
    unsigned threads_used = 0;
    std::size_t blocks = 0;
    bool correctness_passed = false;
    std::size_t true_count = 0;
    std::size_t false_count = 0;
    std::vector<double> kernel_times;
    std::vector<double> baseline_times;
    std::vector<double> classify_times;
    std::vector<double> scatter_times;
    std::size_t auxiliary_bytes = 0;
    std::size_t record_storage_bytes = 0;
    double auxiliary_ratio = 0.0;
    double working_memory_ratio = 0.0;
    long peak_rss_kb = 0;
};

volatile std::uint64_t g_sink = 0;

std::uint64_t splitmix64(std::uint64_t& state) {
    state += 0x9e3779b97f4a7c15ULL;
    std::uint64_t z = state;
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

std::uint64_t hash_mix(std::uint64_t value) {
    return splitmix64(value);
}

bool classify_key(std::uint64_t key, PredicateKind kind) {
    if (kind == PredicateKind::Cheap) {
        return (key % 5U) < 2U;
    }
    std::uint64_t mixed = hash_mix(key);
    if (kind == PredicateKind::Mix) {
        return (mixed % 100U) < 45U;
    }
    for (int round = 0; round < 16; ++round) {
        mixed = hash_mix(mixed ^ (0x9e3779b97f4a7c15ULL +
                                  static_cast<std::uint64_t>(round) *
                                      0x94d049bb133111ebULL));
    }
    return (mixed % 100U) < 45U;
}

struct Predicate {
    PredicateKind kind = PredicateKind::Mix;

    bool operator()(std::uint64_t value) const {
        return classify_key(value, kind);
    }

    template <class Record>
    bool operator()(const Record& record) const {
        return classify_key(record.key, kind);
    }
};

struct Record16 {
    std::uint64_t id;
    std::uint64_t key;
};

struct Record32 {
    std::uint64_t id;
    std::uint64_t key;
    std::uint64_t pad0;
    std::uint64_t pad1;
};

template <class Record>
std::uint64_t record_checksum(const Record& record) {
    if constexpr (std::is_same_v<Record, std::uint64_t>) {
        return record;
    } else if constexpr (std::is_same_v<Record, Record16>) {
        return record.id ^ (record.key + 0x9e3779b97f4a7c15ULL);
    } else {
        return record.id ^ (record.key + 0x9e3779b97f4a7c15ULL) ^
               (record.pad0 + 0xbf58476d1ce4e5b9ULL) ^
               (record.pad1 + 0x94d049bb133111ebULL);
    }
}

double elapsed_seconds(Clock::time_point start, Clock::time_point finish) {
    return std::chrono::duration<double>(finish - start).count();
}

double median_value(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    return values.empty() ? 0.0 : values[values.size() / 2];
}

const char* record_name(RecordKind kind) {
    switch (kind) {
        case RecordKind::U64: return "u64";
        case RecordKind::R16: return "r16";
        case RecordKind::R32: return "r32";
    }
    return "unknown";
}

const char* predicate_name(PredicateKind kind) {
    switch (kind) {
        case PredicateKind::Cheap: return "cheap";
        case PredicateKind::Mix: return "mix";
        case PredicateKind::Heavy: return "heavy";
    }
    return "unknown";
}

bool parse_workload(const std::string& name, RecordKind& record, PredicateKind& predicate) {
    std::string record_token;
    std::string predicate_token;
    const auto dash = name.find('-');
    if (dash == std::string::npos) {
        return false;
    }
    record_token = name.substr(0, dash);
    predicate_token = name.substr(dash + 1);
    if (record_token == "u64") {
        record = RecordKind::U64;
    } else if (record_token == "r16") {
        record = RecordKind::R16;
    } else if (record_token == "r32") {
        record = RecordKind::R32;
    } else {
        return false;
    }
    if (predicate_token == "cheap") {
        predicate = PredicateKind::Cheap;
    } else if (predicate_token == "mix") {
        predicate = PredicateKind::Mix;
    } else if (predicate_token == "heavy") {
        predicate = PredicateKind::Heavy;
    } else {
        return false;
    }
    return true;
}

void print_help(const char* executable) {
    std::cout << "Usage: " << executable << " [options]\n"
              << "  --workload NAME   u64|r16|r32-cheap|mix|heavy (default r32-heavy)\n"
              << "  --n N             records (default workload-dependent)\n"
              << "  --threads N       worker threads, 0 means auto\n"
              << "  --block N         target block records\n"
              << "  --warmup N        warmup rounds\n"
              << "  --rounds N        measured rounds\n"
              << "  --min-speedup X   speed gate (default 5.0)\n"
              << "  --seed N          dataset seed\n"
              << "  --json PATH       JSON report path\n"
              << "  --list            list workloads\n"
              << "  --help            show this help\n";
}

bool parse_args(int argc, char** argv, Config& config) {
    for (int i = 1; i < argc; ++i) {
        const std::string argument = argv[i];
        auto need_value = [&](const char* name) -> const char* {
            if (i + 1 >= argc) {
                std::cerr << "Missing value for " << name << '\n';
                return nullptr;
            }
            return argv[++i];
        };
        if (argument == "--help" || argument == "-h") {
            print_help(argv[0]);
            std::exit(0);
        } else if (argument == "--list") {
            std::cout << "u64-cheap u64-mix u64-heavy r16-cheap r16-mix r16-heavy "
                         "r32-cheap r32-mix r32-heavy\n";
            std::exit(0);
        } else if (argument == "--workload") {
            const char* value = need_value("--workload");
            if (!value) return false;
            config.workload = value;
        } else if (argument == "--n") {
            const char* value = need_value("--n");
            if (!value) return false;
            config.n = std::strtoull(value, nullptr, 10);
        } else if (argument == "--threads") {
            const char* value = need_value("--threads");
            if (!value) return false;
            config.threads = static_cast<unsigned>(std::strtoul(value, nullptr, 10));
        } else if (argument == "--block") {
            const char* value = need_value("--block");
            if (!value) return false;
            config.block_records = std::strtoull(value, nullptr, 10);
        } else if (argument == "--warmup") {
            const char* value = need_value("--warmup");
            if (!value) return false;
            config.warmup = std::atoi(value);
        } else if (argument == "--rounds") {
            const char* value = need_value("--rounds");
            if (!value) return false;
            config.rounds = std::atoi(value);
        } else if (argument == "--min-speedup") {
            const char* value = need_value("--min-speedup");
            if (!value) return false;
            config.required_speedup = std::strtod(value, nullptr);
        } else if (argument == "--seed") {
            const char* value = need_value("--seed");
            if (!value) return false;
            config.seed = std::strtoull(value, nullptr, 10);
        } else if (argument == "--json") {
            const char* value = need_value("--json");
            if (!value) return false;
            config.json_path = value;
        } else {
            std::cerr << "Unknown argument: " << argument << '\n';
            print_help(argv[0]);
            return false;
        }
    }
    return config.warmup >= 0 && config.rounds > 0 && config.required_speedup > 0;
}

template <class Record>
std::vector<Record> make_input(std::size_t n, std::uint64_t seed, RecordKind kind) {
    std::vector<Record> input(n);
    std::uint64_t rng = seed;
    for (std::size_t i = 0; i < n; ++i) {
        if constexpr (std::is_same_v<Record, std::uint64_t>) {
            input[i] = splitmix64(rng);
        } else if constexpr (std::is_same_v<Record, Record16>) {
            input[i] = {static_cast<std::uint64_t>(i), splitmix64(rng)};
        } else {
            input[i] = {static_cast<std::uint64_t>(i), splitmix64(rng),
                        splitmix64(rng), splitmix64(rng)};
        }
        (void)kind;
    }
    return input;
}

template <class Record>
bool records_equal(const Record& left, const Record& right) {
    if constexpr (std::is_same_v<Record, std::uint64_t>) {
        return left == right;
    } else if constexpr (std::is_same_v<Record, Record16>) {
        return left.id == right.id && left.key == right.key;
    } else {
        return left.id == right.id && left.key == right.key &&
               left.pad0 == right.pad0 && left.pad1 == right.pad1;
    }
}

template <class Record>
Outcome run_workload(const Config& config, RecordKind record_kind,
                     PredicateKind predicate_kind) {
    Predicate predicate{predicate_kind};
    std::vector<Record> input = make_input<Record>(config.n, config.seed, record_kind);

    std::vector<Record> expected = input;
    const auto expected_boundary =
        std::stable_partition(expected.begin(), expected.end(), predicate);
    const std::size_t expected_true =
        static_cast<std::size_t>(expected_boundary - expected.begin());

    Options options{config.threads, config.block_records};
    StablePartitionKernel<Record> kernel(options);
    std::vector<Record> check_work = input;
    const stable_partition::Report check_report = kernel.partition(check_work, predicate);

    Outcome outcome;
    outcome.workload = config.workload;
    outcome.record_kind = record_kind;
    outcome.predicate_kind = predicate_kind;
    outcome.n = config.n;
    outcome.record_size = sizeof(Record);
    outcome.threads_used = check_report.metrics.worker_threads;
    outcome.blocks = check_report.metrics.blocks;
    outcome.true_count = check_report.true_count;
    outcome.false_count = check_report.false_count;
    outcome.auxiliary_bytes = check_report.metrics.auxiliary_bytes;
    outcome.record_storage_bytes = check_report.metrics.record_storage_bytes;
    outcome.auxiliary_ratio = check_report.metrics.auxiliary_ratio;
    outcome.working_memory_ratio = check_report.metrics.working_memory_ratio;

    outcome.correctness_passed = check_report.ok() &&
                                 check_report.true_count == expected_true &&
                                 check_report.false_count == config.n - expected_true;
    if (outcome.correctness_passed) {
        for (std::size_t i = 0; i < config.n; ++i) {
            if (!records_equal(check_work[i], expected[i])) {
                outcome.correctness_passed = false;
                break;
            }
        }
    }

    std::vector<Record> kernel_work = input;
    std::vector<Record> baseline_work = input;
    outcome.kernel_times.reserve(config.rounds);
    outcome.baseline_times.reserve(config.rounds);
    outcome.classify_times.reserve(config.rounds);
    outcome.scatter_times.reserve(config.rounds);

    auto restore = [&](std::vector<Record>& work) {
        std::copy(input.begin(), input.end(), work.begin());
    };

    for (int round = 0; round < config.warmup + config.rounds; ++round) {
        restore(kernel_work);
        const auto kernel_start = Clock::now();
        const stable_partition::Report kernel_report =
            kernel.partition(kernel_work, predicate);
        const auto kernel_finish = Clock::now();
        if (!kernel_report.ok()) {
            std::cerr << "Kernel run failed for workload " << config.workload << '\n';
            std::exit(1);
        }
        g_sink += record_checksum(kernel_work.front()) +
                  record_checksum(kernel_work.back()) + kernel_report.true_count;

        restore(baseline_work);
        const auto baseline_start = Clock::now();
        const auto boundary =
            std::stable_partition(baseline_work.begin(), baseline_work.end(), predicate);
        const auto baseline_finish = Clock::now();
        g_sink += static_cast<std::uint64_t>(boundary - baseline_work.begin()) +
                  record_checksum(baseline_work.front()) +
                  record_checksum(baseline_work.back());

        if (round >= config.warmup) {
            outcome.kernel_times.push_back(elapsed_seconds(kernel_start, kernel_finish));
            outcome.baseline_times.push_back(elapsed_seconds(baseline_start, baseline_finish));
            outcome.classify_times.push_back(kernel_report.metrics.classify_seconds);
            outcome.scatter_times.push_back(kernel_report.metrics.scatter_seconds);
        }
    }

    struct rusage usage {};
    getrusage(RUSAGE_SELF, &usage);
    outcome.peak_rss_kb = usage.ru_maxrss;
    return outcome;
}

std::string utc_timestamp() {
    std::time_t now = std::time(nullptr);
    std::tm utc{};
#if defined(_WIN32)
    gmtime_s(&utc, &now);
#else
    gmtime_r(&now, &utc);
#endif
    char buffer[32];
    std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &utc);
    return buffer;
}

std::string load_average() {
    std::ifstream file("/proc/loadavg");
    std::string load;
    std::getline(file, load);
    return load;
}

void write_time_array(std::ofstream& output, const char* key,
                      const std::vector<double>& values, bool trailing_comma) {
    output << "    \"" << key << "\": [";
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) output << ", ";
        output << values[i];
    }
    output << "]" << (trailing_comma ? "," : "") << '\n';
}

bool write_report(const Config& config, const Outcome& outcome) {
    const double kernel_median = median_value(outcome.kernel_times);
    const double baseline_median = median_value(outcome.baseline_times);
    const double classify_median = median_value(outcome.classify_times);
    const double scatter_median = median_value(outcome.scatter_times);
    const double kernel_throughput = static_cast<double>(outcome.n) / kernel_median;
    const double baseline_throughput = static_cast<double>(outcome.n) / baseline_median;
    const double speedup = baseline_median / kernel_median;
    const bool speed_passed = speedup >= config.required_speedup;
    const bool memory_passed = outcome.auxiliary_ratio <= 1.2;
    const bool overall = outcome.correctness_passed && speed_passed && memory_passed;

    struct utsname system_info {};
    uname(&system_info);

    std::ofstream output(config.json_path);
    if (!output) {
        std::cerr << "Cannot write JSON report: " << config.json_path << '\n';
        std::exit(2);
    }

    output << std::setprecision(17) << std::fixed;
    output << "{\n";
    output << "  \"uid\": \"5-0137\",\n";
    output << "  \"task\": \"parallel stable partition batch kernel\",\n";
    output << "  \"workload\": \"" << outcome.workload << "\",\n";
    output << "  \"generated_at_utc\": \"" << utc_timestamp() << "\",\n";
    output << "  \"environment\": {\n";
    output << "    \"sysname\": \"" << system_info.sysname << "\",\n";
    output << "    \"release\": \"" << system_info.release << "\",\n";
    output << "    \"machine\": \"" << system_info.machine << "\",\n";
    output << "    \"hardware_concurrency\": " << std::thread::hardware_concurrency() << ",\n";
    output << "    \"loadavg\": \"" << load_average() << "\"\n";
    output << "  },\n";
    output << "  \"config\": {\n";
    output << "    \"record_kind\": \"" << record_name(outcome.record_kind) << "\",\n";
    output << "    \"predicate_kind\": \"" << predicate_name(outcome.predicate_kind) << "\",\n";
    output << "    \"records\": " << outcome.n << ",\n";
    output << "    \"record_size_bytes\": " << outcome.record_size << ",\n";
    output << "    \"threads_requested\": " << config.threads << ",\n";
    output << "    \"threads_used\": " << outcome.threads_used << ",\n";
    output << "    \"block_records_requested\": " << config.block_records << ",\n";
    output << "    \"blocks\": " << outcome.blocks << ",\n";
    output << "    \"warmup_rounds\": " << config.warmup << ",\n";
    output << "    \"measured_rounds\": " << config.rounds << ",\n";
    output << "    \"seed\": \"" << config.seed << "\"\n";
    output << "  },\n";
    output << "  \"correctness\": {\n";
    output << "    \"passed\": " << (outcome.correctness_passed ? "true" : "false") << ",\n";
    output << "    \"reference\": \"std::stable_partition\",\n";
    output << "    \"compared_records\": " << outcome.n << ",\n";
    output << "    \"true_count\": " << outcome.true_count << ",\n";
    output << "    \"false_count\": " << outcome.false_count << "\n";
    output << "  },\n";
    output << "  \"kernel\": {\n";
    output << "    \"median_seconds\": " << kernel_median << ",\n";
    output << "    \"min_seconds\": " << *std::min_element(outcome.kernel_times.begin(),
                                                          outcome.kernel_times.end())
           << ",\n";
    output << "    \"median_records_per_second\": " << kernel_throughput << ",\n";
    output << "    \"median_classify_seconds\": " << classify_median << ",\n";
    output << "    \"median_scatter_seconds\": " << scatter_median << ",\n";
    write_time_array(output, "times_seconds", outcome.kernel_times, false);
    output << "  },\n";
    output << "  \"std_stable_partition\": {\n";
    output << "    \"median_seconds\": " << baseline_median << ",\n";
    output << "    \"min_seconds\": " << *std::min_element(outcome.baseline_times.begin(),
                                                            outcome.baseline_times.end())
           << ",\n";
    output << "    \"median_records_per_second\": " << baseline_throughput << ",\n";
    write_time_array(output, "times_seconds", outcome.baseline_times, false);
    output << "  },\n";
    output << "  \"comparison\": {\n";
    output << "    \"speedup_median\": " << speedup << ",\n";
    output << "    \"required_speedup\": " << config.required_speedup << ",\n";
    output << "    \"speed_gate_passed\": " << (speed_passed ? "true" : "false") << "\n";
    output << "  },\n";
    output << "  \"memory\": {\n";
    output << "    \"record_storage_bytes\": " << outcome.record_storage_bytes << ",\n";
    output << "    \"auxiliary_bytes\": " << outcome.auxiliary_bytes << ",\n";
    output << "    \"auxiliary_ratio_to_record_storage\": " << outcome.auxiliary_ratio << ",\n";
    output << "    \"working_memory_ratio_to_record_storage\": "
           << outcome.working_memory_ratio << ",\n";
    output << "    \"required_max_auxiliary_ratio\": 1.2,\n";
    output << "    \"memory_gate_passed\": " << (memory_passed ? "true" : "false") << ",\n";
    output << "    \"process_max_rss_kb\": " << outcome.peak_rss_kb << "\n";
    output << "  },\n";
    output << "  \"overall_passed\": " << (overall ? "true" : "false") << "\n";
    output << "}\n";
    output.close();

    std::cout << "workload=" << outcome.workload << " records=" << outcome.n
              << " record_bytes=" << outcome.record_size
              << " threads=" << outcome.threads_used << " blocks=" << outcome.blocks << '\n';
    std::cout << "kernel median " << kernel_median << " s (" << kernel_throughput
              << " records/s; classify=" << classify_median
              << " scatter=" << scatter_median << ")\n";
    std::cout << "std::stable_partition median " << baseline_median << " s ("
              << baseline_throughput << " records/s)\n";
    std::cout << "speedup=" << speedup << " required>=" << config.required_speedup
              << " gate=" << (speed_passed ? "PASS" : "FAIL") << '\n';
    std::cout << "auxiliary_ratio=" << outcome.auxiliary_ratio
              << " required<=1.2 gate=" << (memory_passed ? "PASS" : "FAIL") << '\n';
    std::cout << "correctness=" << (outcome.correctness_passed ? "PASS" : "FAIL") << '\n';
    std::cout << "report=" << config.json_path << '\n';
    return overall;
}

}  // namespace

int main(int argc, char** argv) {
    Config config;
    if (!parse_args(argc, argv, config)) {
        print_help(argv[0]);
        return 2;
    }

    RecordKind record_kind;
    PredicateKind predicate_kind;
    if (!parse_workload(config.workload, record_kind, predicate_kind)) {
        std::cerr << "Invalid workload: " << config.workload << '\n';
        print_help(argv[0]);
        return 2;
    }

    if (config.n == 0) {
        config.n = record_kind == RecordKind::R32 ? 8'388'608ULL : 16'777'216ULL;
    }

    bool passed = false;
    switch (record_kind) {
        case RecordKind::U64: {
            Outcome outcome = run_workload<std::uint64_t>(config, record_kind, predicate_kind);
            passed = write_report(config, outcome);
            break;
        }
        case RecordKind::R16: {
            Outcome outcome = run_workload<Record16>(config, record_kind, predicate_kind);
            passed = write_report(config, outcome);
            break;
        }
        case RecordKind::R32: {
            Outcome outcome = run_workload<Record32>(config, record_kind, predicate_kind);
            passed = write_report(config, outcome);
            break;
        }
    }
    return passed ? 0 : 1;
}
