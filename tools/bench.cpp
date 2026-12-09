#include "wasmflow/wasm_validator.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <string>
#include <sys/resource.h>
#include <vector>

namespace {

class BinaryBuilder {
 public:
  void byte(std::uint8_t value) { bytes_.push_back(value); }

  void uleb(std::uint64_t value) {
    while (value >= 0x80) {
      bytes_.push_back(static_cast<std::uint8_t>((value & 0x7f) | 0x80));
      value >>= 7;
    }
    bytes_.push_back(static_cast<std::uint8_t>(value));
  }

  void raw(const std::vector<std::uint8_t>& value) {
    bytes_.insert(bytes_.end(), value.begin(), value.end());
  }

  void section(std::uint8_t id, const std::vector<std::uint8_t>& payload) {
    byte(id);
    uleb(payload.size());
    raw(payload);
  }

  const std::vector<std::uint8_t>& data() const { return bytes_; }
  std::vector<std::uint8_t> take() { return std::move(bytes_); }

 private:
  std::vector<std::uint8_t> bytes_;
};

std::vector<std::uint8_t> build_dense_module(std::uint32_t function_count,
                                             std::uint32_t constants_per_body) {
  BinaryBuilder module;
  module.raw({0x00, 0x61, 0x73, 0x6d, 0x01, 0x00, 0x00, 0x00});

  BinaryBuilder types;
  types.uleb(1);
  types.byte(0x60);
  types.uleb(0);
  types.uleb(1);
  types.byte(0x7f);
  module.section(0x01, types.take());

  BinaryBuilder functions;
  functions.uleb(function_count);
  for (std::uint32_t i = 0; i < function_count; ++i) functions.uleb(0);
  module.section(0x03, functions.take());

  BinaryBuilder exports;
  exports.uleb(1);
  exports.uleb(1);
  exports.byte('f');
  exports.byte(0x00);
  exports.uleb(0);
  module.section(0x07, exports.take());

  BinaryBuilder code;
  code.uleb(function_count);
  for (std::uint32_t function = 0; function < function_count; ++function) {
    BinaryBuilder body;
    body.byte(0x00);
    for (std::uint32_t i = 0; i < constants_per_body; ++i) {
      body.byte(0x41);  // i32.const
      body.uleb(0);     // zero is a one-byte signed LEB
    }
    for (std::uint32_t i = 1; i < constants_per_body; ++i) {
      body.byte(0x1a);
    }
    body.byte(0x0b);
    const std::vector<std::uint8_t> body_bytes = body.take();
    code.uleb(body_bytes.size());
    code.raw(body_bytes);
  }
  module.section(0x0a, code.take());
  return module.take();
}

long read_peak_rss_kib() {
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) != 0) return -1;
  return usage.ru_maxrss;
}

double seconds_now() {
  return std::chrono::duration<double>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}

void print_usage(const char* program) {
  std::printf(
      "Usage: %s [--functions N] [--instr K] [--chunk N] [--runs N] "
      "[--report PATH]\n",
      program);
}

}  // namespace

int main(int argc, char** argv) {
  std::uint32_t function_count = 21000;
  std::uint32_t constants_per_body = 1024;
  std::size_t chunk_size = 65536;
  int runs = 5;
  std::string report_path = "artifacts/benchmark-report.json";
  std::string write_module_path;

  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    auto next = [&](const char* name) -> const char* {
      if (++i >= argc) {
        std::fprintf(stderr, "%s requires a value\n", name);
        std::exit(2);
      }
      return argv[i];
    };
    if (arg == "--functions") function_count = static_cast<std::uint32_t>(std::strtoul(next(arg.c_str()), nullptr, 10));
    else if (arg == "--instr") constants_per_body = static_cast<std::uint32_t>(std::strtoul(next(arg.c_str()), nullptr, 10));
    else if (arg == "--chunk") chunk_size = static_cast<std::size_t>(std::strtoull(next(arg.c_str()), nullptr, 10));
    else if (arg == "--runs") runs = std::atoi(next(arg.c_str()));
    else if (arg == "--report") report_path = next(arg.c_str());
    else if (arg == "--write-module") write_module_path = next(arg.c_str());
    else if (arg == "--help" || arg == "-h") {
      print_usage(argv[0]);
      return 0;
    } else {
      std::fprintf(stderr, "unknown argument: %s\n", arg.c_str());
      print_usage(argv[0]);
      return 2;
    }
  }
  if (chunk_size == 0 || runs <= 0 || function_count == 0 ||
      constants_per_body == 0) {
    std::fprintf(stderr, "invalid benchmark parameters\n");
    return 2;
  }

  const std::vector<std::uint8_t> module =
      build_dense_module(function_count, constants_per_body);
  if (!write_module_path.empty()) {
    std::ofstream module_out(write_module_path, std::ios::binary | std::ios::trunc);
    if (!module_out) {
      std::fprintf(stderr, "cannot write module %s\n", write_module_path.c_str());
      return 2;
    }
    module_out.write(reinterpret_cast<const char*>(module.data()),
                     static_cast<std::streamsize>(module.size()));
  }
  const long rss_before_kib = read_peak_rss_kib();

  std::vector<double> elapsed;
  std::uint64_t parser_bytes = 0;
  bool all_valid = true;
  std::string last_error;
  for (int run = 0; run < runs; ++run) {
    wasmflow::Validator validator;
    const double start = seconds_now();
    for (std::size_t offset = 0; offset < module.size(); offset += chunk_size) {
      const std::size_t length =
          std::min(chunk_size, module.size() - offset);
      if (!validator.feed(module.data() + offset, length)) {
        all_valid = false;
        last_error = validator.report().error_code + ":" +
                     std::to_string(validator.report().offset);
        break;
      }
    }
    if (all_valid && !validator.finish()) {
      all_valid = false;
      last_error = validator.report().error_code + ":" +
                   std::to_string(validator.report().offset);
    }
    const double finish = seconds_now();
    if (!all_valid) break;
    elapsed.push_back(finish - start);
    parser_bytes = validator.report().parser_bytes;
  }

  if (!all_valid) {
    std::fprintf(stderr, "benchmark module failed validation: %s\n",
                 last_error.c_str());
    return 1;
  }

  std::sort(elapsed.begin(), elapsed.end());
  const double best_seconds = elapsed.front();
  const double median_seconds = elapsed[elapsed.size() / 2];
  const double bytes = static_cast<double>(module.size());
  const double best_mb_s = bytes / best_seconds / 1'000'000.0;
  const double median_mb_s = bytes / median_seconds / 1'000'000.0;
  const double parser_ratio = static_cast<double>(parser_bytes) / bytes;
  const long peak_rss_kib_value = read_peak_rss_kib();
  const std::uint64_t peak_rss_bytes =
      static_cast<std::uint64_t>(std::max(0L, peak_rss_kib_value)) * 1024ULL;
  const bool throughput_pass = best_mb_s > 120.0;
  const bool memory_pass = parser_ratio <= 1.25;

  std::printf(
      "module=%zu bytes functions=%u constants/body=%u chunk=%zu runs=%zu\n"
      "best=%.3f s (%.2f MB/s, %.2f MiB/s) median=%.2f MB/s\n"
      "parser_accounted=%llu bytes ratio=%.4f peak_rss=%llu bytes "
      "(before=%ld KiB)\n"
      "gates: throughput>=120 MB/s %s; parser_workset<=1.25x %s\n",
      module.size(), function_count, constants_per_body, chunk_size,
      elapsed.size(), best_seconds, best_mb_s,
      bytes / best_seconds / (1024.0 * 1024.0), median_mb_s,
      static_cast<unsigned long long>(parser_bytes), parser_ratio,
      static_cast<unsigned long long>(peak_rss_bytes), rss_before_kib,
      throughput_pass ? "PASS" : "FAIL", memory_pass ? "PASS" : "FAIL");

  if (!report_path.empty()) {
    std::ofstream out(report_path);
    if (!out) {
      std::fprintf(stderr, "cannot write %s\n", report_path.c_str());
      return 2;
    }
    out << "{\n"
        << "  \"tool\": \"wasmflow-bench\",\n"
        << "  \"module_bytes\": " << module.size() << ",\n"
        << "  \"function_count\": " << function_count << ",\n"
        << "  \"constants_per_body\": " << constants_per_body << ",\n"
        << "  \"chunk_size\": " << chunk_size << ",\n"
        << "  \"runs\": " << elapsed.size() << ",\n"
        << "  \"best_seconds\": " << best_seconds << ",\n"
        << "  \"median_seconds\": " << median_seconds << ",\n"
        << "  \"best_mb_per_s_decimal\": " << best_mb_s << ",\n"
        << "  \"median_mb_per_s_decimal\": " << median_mb_s << ",\n"
        << "  \"threshold_mb_per_s\": 120.0,\n"
        << "  \"throughput_pass\": " << (throughput_pass ? "true" : "false")
        << ",\n"
        << "  \"parser_accounted_bytes\": " << parser_bytes << ",\n"
        << "  \"parser_workset_ratio\": " << parser_ratio << ",\n"
        << "  \"memory_limit_ratio\": 1.25,\n"
        << "  \"memory_pass\": " << (memory_pass ? "true" : "false") << ",\n"
        << "  \"peak_rss_bytes\": " << peak_rss_bytes << ",\n"
        << "  \"rss_before_generation_kib\": " << rss_before_kib << ",\n"
        << "  \"all_valid\": true\n"
        << "}\n";
  }
  return (throughput_pass && memory_pass) ? 0 : 1;
}
