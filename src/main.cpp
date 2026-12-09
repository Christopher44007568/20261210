#include "wasmflow/wasm_validator.hpp"

#include <cstdint>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace {

void print_usage(const char* program) {
  std::cout <<
      "Usage: " << program << " validate [options] <module.wasm|->\n"
      "\n"
      "Options:\n"
      "  --chunk-size N   Feed at most N bytes per call (default: 65536;\n"
      "                   use 1 for byte-at-a-time equivalence checks)\n"
      "  --json           Print the full deterministic JSON report\n"
      "  --quiet          Print only machine-readable status/error\n"
      "  --help           Show this help\n"
      "\n"
      "Exit codes: 0 valid, 3 invalid module, 2 usage or I/O error.\n";
}

std::string kind_name(std::uint8_t kind) {
  switch (kind) {
    case 0: return "func";
    case 1: return "table";
    case 2: return "memory";
    case 3: return "global";
    case 4: return "tag";
    default: return "unknown";
  }
}

int run_file(const std::string& path, std::size_t chunk_size, bool json,
             bool quiet) {
  FILE* input = nullptr;
  if (path == "-") {
    input = stdin;
  } else {
    input = std::fopen(path.c_str(), "rb");
    if (input == nullptr) {
      std::fprintf(stderr, "cannot open %s: %s\n", path.c_str(),
                   std::strerror(errno));
      return 2;
    }
  }

  wasmflow::Validator validator;
  std::vector<std::uint8_t> chunk(chunk_size);
  bool io_error = false;
  while (true) {
    std::size_t read_count = std::fread(chunk.data(), 1, chunk.size(), input);
    if (read_count != 0 && !validator.feed(chunk.data(), read_count)) break;
    if (read_count < chunk.size()) {
      if (std::ferror(input)) io_error = true;
      break;
    }
  }
  if (path != "-") std::fclose(input);

  const wasmflow::Report* report = &validator.report();
  if (!io_error && report->ok == false && report->error_code == "OK") {
    if (!validator.finish()) report = &validator.report();
  } else if (!io_error && !validator.report().ok) {
    // Feed already recorded the first parse error.
  } else if (!io_error) {
    if (!validator.finish()) report = &validator.report();
  }

  if (io_error) {
    std::fprintf(stderr, "I/O error while reading %s\n", path.c_str());
    return 2;
  }

  if (json) {
    std::cout << wasmflow::report_to_json(*report, true) << '\n';
  } else if (!quiet) {
    if (report->ok) {
      std::cout << "VALID " << report->bytes_received
                << " bytes; sections=" << report->section_count
                << " types=" << report->type_count
                << " functions=" << report->function_count
                << " code=" << report->code_count
                << " imports=" << report->imports.size()
                << " exports=" << report->exports.size()
                << " instructions=" << report->instruction_count << '\n';
      for (const wasmflow::ImportEntry& entry : report->imports) {
        std::cout << "  import " << kind_name(entry.kind) << ' '
                  << entry.module << '.' << entry.name << " index="
                  << entry.index << '\n';
      }
      for (const wasmflow::ExportEntry& entry : report->exports) {
        std::cout << "  export " << kind_name(entry.kind) << ' '
                  << entry.name << " index=" << entry.index << '\n';
      }
    } else {
      std::cout << "INVALID " << report->error_code << " at offset "
                << report->offset << " (token " << report->token_offset
                << "): " << report->message << '\n';
    }
  } else {
    std::cout << (report->ok ? "valid" : "invalid") << ' '
              << report->error_code << ' ' << report->offset << '\n';
  }
  return report->ok ? 0 : 3;
}

}  // namespace

int main(int argc, char** argv) {
  std::string command = "validate";
  std::string path;
  std::size_t chunk_size = 65536;
  bool json = false;
  bool quiet = false;

  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg == "--help" || arg == "-h") {
      print_usage(argv[0]);
      return 0;
    } else if (arg == "validate" && path.empty()) {
      command = arg;
    } else if (arg == "--json") {
      json = true;
    } else if (arg == "--quiet") {
      quiet = true;
    } else if (arg == "--chunk-size") {
      if (++i >= argc) {
        std::fprintf(stderr, "--chunk-size requires a value\n");
        return 2;
      }
      chunk_size = static_cast<std::size_t>(std::strtoull(argv[i], nullptr, 10));
      if (chunk_size == 0) {
        std::fprintf(stderr, "--chunk-size must be positive\n");
        return 2;
      }
    } else if (arg.rfind("--chunk-size=", 0) == 0) {
      chunk_size = static_cast<std::size_t>(
          std::strtoull(arg.c_str() + 13, nullptr, 10));
      if (chunk_size == 0) {
        std::fprintf(stderr, "--chunk-size must be positive\n");
        return 2;
      }
    } else if (arg != "-" && !arg.empty() && arg[0] == '-') {
      std::fprintf(stderr, "unknown option: %s\n", arg.c_str());
      print_usage(argv[0]);
      return 2;
    } else if (path.empty()) {
      path = arg;
    } else {
      std::fprintf(stderr, "unexpected argument: %s\n", arg.c_str());
      return 2;
    }
  }

  if (command != "validate" || path.empty()) {
    print_usage(argv[0]);
    return 2;
  }
  return run_file(path, chunk_size, json, quiet);
}
