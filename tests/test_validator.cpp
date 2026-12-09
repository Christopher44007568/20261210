#include "wasmflow/wasm_validator.hpp"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <sstream>
#include <string>
#include <vector>

using namespace wasmflow;

namespace {

int g_failures = 0;
int g_checks = 0;

#define CHECK(condition)                                                                          \
  do {                                                                                           \
    ++g_checks;                                                                                  \
    if (!(condition)) {                                                                          \
      ++g_failures;                                                                             \
      std::cerr << "CHECK failed: " << #condition << " at " << __FILE__ << ':' << __LINE__       \
                << '\n';                                                                         \
    }                                                                                            \
  } while (0)

#define CHECK_EQ(actual, expected)                                                               \
  do {                                                                                           \
    ++g_checks;                                                                                  \
    auto actual_value_ = (actual);                                                              \
    auto expected_value_ = (expected);                                                           \
    if (!(actual_value_ == expected_value_)) {                                                  \
      ++g_failures;                                                                             \
      std::cerr << "CHECK_EQ failed: " << #actual << " == " << #expected                         \
                << " at " << __FILE__ << ':' << __LINE__ << " (" << actual_value_               \
                << " != " << expected_value_ << ")\n";                                          \
    }                                                                                            \
  } while (0)

std::vector<std::uint8_t> hex_bytes(const std::string& hex) {
  std::vector<std::uint8_t> result;
  for (std::size_t i = 0; i + 1 < hex.size(); i += 2) {
    auto nibble = [](char ch) -> int {
      if (ch >= '0' && ch <= '9') return ch - '0';
      if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
      if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
      return -1;
    };
    int high = nibble(hex[i]);
    int low = nibble(hex[i + 1]);
    if (high < 0 || low < 0) throw std::runtime_error("bad hex");
    result.push_back(static_cast<std::uint8_t>((high << 4) | low));
  }
  return result;
}

std::vector<std::uint8_t> read_file(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) return {};
  std::vector<std::uint8_t> result((std::istreambuf_iterator<char>(input)),
                                   std::istreambuf_iterator<char>());
  return result;
}

Report run_chunked(const std::vector<std::uint8_t>& bytes, std::size_t chunk,
                   std::uint32_t seed = 0, bool randomize = false) {
  Validator validator;
  std::mt19937 rng(seed);
  std::size_t offset = 0;
  while (offset < bytes.size()) {
    std::size_t length = chunk;
    if (randomize) {
      const std::size_t maximum = std::max<std::size_t>(1, chunk);
      length = 1 + rng() % maximum;
    }
    length = std::min(length, bytes.size() - offset);
    if (!validator.feed(bytes.data() + offset, length)) break;
    offset += length;
  }
  if (validator.report().ok || validator.report().error == ErrorKind::None) {
    validator.finish();
  }
  return validator.report();
}

struct Canonical {
  bool ok = false;
  ErrorKind error = ErrorKind::None;
  std::string error_code_text;
  std::string message;
  std::uint64_t offset = 0;
  std::uint64_t token_offset = 0;
  std::vector<ImportEntry> imports;
  std::vector<ExportEntry> exports;
  std::vector<CustomSectionInfo> customs;
  std::uint64_t types = 0, functions = 0, code_count = 0, exports_count = 0;
  std::uint64_t instructions = 0;
};

Canonical canonical(const Report& report) {
  Canonical result;
  result.ok = report.ok;
  result.error = report.error;
  result.error_code_text = report.error_code;
  result.message = report.message;
  result.offset = report.offset;
  result.token_offset = report.token_offset;
  result.imports = report.imports;
  result.exports = report.exports;
  result.customs = report.custom_sections;
  result.types = report.type_count;
  result.functions = report.function_count;
  result.code_count = report.code_count;
  result.exports_count = report.export_count;
  result.instructions = report.instruction_count;
  return result;
}

bool same_canonical(const Report& whole, const Report& chunked) {
  return canonical(whole).ok == canonical(chunked).ok &&
         canonical(whole).error == canonical(chunked).error &&
         canonical(whole).error_code_text ==
             canonical(chunked).error_code_text &&
         canonical(whole).message == canonical(chunked).message &&
         canonical(whole).offset == canonical(chunked).offset &&
         canonical(whole).token_offset == canonical(chunked).token_offset &&
         canonical(whole).imports == canonical(chunked).imports &&
         canonical(whole).exports == canonical(chunked).exports &&
         canonical(whole).customs == canonical(chunked).customs &&
         canonical(whole).types == canonical(chunked).types &&
         canonical(whole).functions == canonical(chunked).functions &&
         canonical(whole).code_count == canonical(chunked).code_count &&
         canonical(whole).exports_count == canonical(chunked).exports_count &&
         canonical(whole).instructions == canonical(chunked).instructions;
}

class Builder {
 public:
  void u8(std::uint8_t value) { bytes_.push_back(value); }
  void leb(std::uint64_t value) {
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
    u8(id);
    leb(payload.size());
    raw(payload);
  }
  std::vector<std::uint8_t> take() { return std::move(bytes_); }

 private:
  std::vector<std::uint8_t> bytes_;
};

std::vector<std::uint8_t> header() { return hex_bytes("0061736d01000000"); }

void test_minimal_known_module() {
  const auto module = hex_bytes(
      "0061736d010000000104016000000302010007050101660000"
      "0a0701050041011a0b");
  Report whole = validate_vector(module);
  CHECK(whole.ok);
  if (!whole.ok) std::cerr << whole.error_code << ' ' << whole.offset << ' ' << whole.message << '\n';
  CHECK_EQ(whole.exports.size(), 1u);
  CHECK_EQ(whole.exports[0].name, std::string("f"));
  CHECK_EQ(whole.exports[0].kind, 0);
  CHECK_EQ(whole.exports[0].index, 0u);
  CHECK_EQ(whole.code_count, 1u);
  CHECK_EQ(whole.instruction_count, 3u);

  for (std::size_t chunk : {1u, 2u, 3u, 4u, 5u, 7u, 8u, 13u, 64u}) {
    Report chunked = run_chunked(module, chunk);
    CHECK(same_canonical(whole, chunked));
    if (!same_canonical(whole, chunked)) {
      std::cerr << "chunk " << chunk << ": " << chunked.error_code << " at "
                << chunked.offset << " vs whole " << whole.error_code << " at "
                << whole.offset << '\n';
    }
  }
  for (std::uint32_t seed = 1; seed <= 32; ++seed) {
    Report chunked = run_chunked(module, 37, seed, true);
    CHECK(same_canonical(whole, chunked));
  }
}

void test_rich_fixture_chunk_equivalence() {
  const auto module = read_file("tests/fixtures/rich.wasm");
  if (module.empty()) {
    std::cout << "SKIP rich fixture (not found)\n";
    return;
  }
  Report whole = validate_vector(module);
  CHECK(whole.ok);
  if (!whole.ok) {
    std::cerr << "rich fixture rejected: " << whole.error_code << " at "
              << whole.offset << ' ' << whole.message << '\n';
  }
  CHECK_EQ(whole.imports.size(), 4u);
  CHECK_EQ(whole.exports.size(), 13u);
  CHECK_EQ(whole.custom_sections.size(), 2u);
  CHECK_EQ(whole.code_count, 9u);

  for (std::size_t chunk : {1u, 2u, 3u, 5u, 7u, 11u, 64u, 257u, 4096u}) {
    Report chunked = run_chunked(module, chunk);
    CHECK(same_canonical(whole, chunked));
  }
  for (std::uint32_t seed = 1; seed <= 64; ++seed) {
    Report chunked = run_chunked(module, 128, seed * 7919u + 13, true);
    CHECK(same_canonical(whole, chunked));
  }
}

void test_cross_package_manifest_and_references() {
  Builder module;
  module.raw(header());

  Builder types;
  types.leb(2);
  types.u8(0x60);
  types.leb(0);
  types.leb(1);
  types.u8(0x7f);
  types.u8(0x60);
  types.leb(1);
  types.u8(0x7f);
  types.leb(0);
  module.section(0x01, types.take());

  Builder imports;
  imports.leb(4);
  imports.leb(6); imports.raw(std::vector<std::uint8_t>({'c','o','m','m','o','n'}));
  imports.leb(3); imports.raw(std::vector<std::uint8_t>({'l','o','g'}));
  imports.u8(0x00); imports.leb(1);

  imports.leb(4); imports.raw(std::vector<std::uint8_t>({'u','s','e','r'}));
  imports.leb(3); imports.raw(std::vector<std::uint8_t>({'u','i','d'}));
  imports.u8(0x03); imports.u8(0x7e); imports.u8(0x00);

  imports.leb(7); imports.raw(std::vector<std::uint8_t>({'c','a','t','a','l','o','g'}));
  imports.leb(5); imports.raw(std::vector<std::uint8_t>({'i','t','e','m','s'}));
  imports.u8(0x01); imports.u8(0x70); imports.u8(0x00); imports.leb(4);

  imports.leb(5); imports.raw(std::vector<std::uint8_t>({'o','r','d','e','r'}));
  imports.leb(6); imports.raw(std::vector<std::uint8_t>({'m','e','m','o','r','y'}));
  imports.u8(0x02); imports.u8(0x00); imports.leb(1);
  module.section(0x02, imports.take());

  Builder functions;
  functions.leb(2);
  functions.leb(1);
  functions.leb(0);
  module.section(0x03, functions.take());

  Builder exports;
  exports.leb(6);
  auto export_entry = [&](const std::string& name, std::uint8_t kind,
                          std::uint32_t index) {
    exports.leb(name.size());
    exports.raw(std::vector<std::uint8_t>(name.begin(), name.end()));
    exports.u8(kind);
    exports.leb(index);
  };
  export_entry("use", 0, 1);
  export_entry("answer", 0, 2);
  export_entry("common.log", 0, 0);
  export_entry("uid", 3, 0);
  export_entry("catalog.items", 1, 0);
  export_entry("order.memory", 2, 0);
  module.section(0x07, exports.take());

  Builder code;
  code.leb(2);
  {
    std::vector<std::uint8_t> body = {0x00, 0x20, 0x00, 0x10, 0x00, 0x0b};
    code.leb(body.size());
    code.raw(body);
  }
  {
    std::vector<std::uint8_t> body = {0x00, 0x41, 0x2a, 0x0b};
    code.leb(body.size());
    code.raw(body);
  }
  module.section(0x0a, code.take());

  const auto bytes = module.take();
  Report whole = validate_vector(bytes);
  CHECK(whole.ok);
  if (!whole.ok) std::cerr << whole.error_code << ' ' << whole.offset << ' ' << whole.message << '\n';
  CHECK_EQ(whole.imports.size(), 4u);
  CHECK_EQ(whole.imports[0].module, std::string("common"));
  CHECK_EQ(whole.imports[0].name, std::string("log"));
  CHECK_EQ(whole.imports[0].kind, 0);
  CHECK_EQ(whole.imports[0].index, 0u);
  CHECK_EQ(whole.imports[1].module, std::string("user"));
  CHECK_EQ(whole.imports[1].kind, 3);
  CHECK_EQ(whole.imports[1].index, 0u);
  CHECK_EQ(whole.imports[2].kind, 1);
  CHECK_EQ(whole.imports[2].index, 0u);
  CHECK_EQ(whole.imports[3].kind, 2);
  CHECK_EQ(whole.imports[3].index, 0u);
  CHECK_EQ(whole.exports.size(), 6u);
  CHECK_EQ(whole.exports[0].index, 1u);
  CHECK_EQ(whole.exports[1].index, 2u);

  for (std::size_t chunk : {1u, 2u, 3u, 17u, 128u}) {
    Report chunked = run_chunked(bytes, chunk);
    CHECK(same_canonical(whole, chunked));
  }
}

void test_feature_fixture_chunk_equivalence() {
  const auto module = read_file("tests/fixtures/features.wasm");
  if (module.empty()) {
    std::cout << "SKIP feature fixture (not found)\n";
    return;
  }
  Report whole = validate_vector(module);
  CHECK(whole.ok);
  if (!whole.ok) {
    std::cerr << "feature fixture rejected: " << whole.error_code << " at "
              << whole.offset << ' ' << whole.message << '\n';
  }
  CHECK_EQ(whole.memory_count, 3u);
  CHECK_EQ(whole.code_count, 7u);
  for (std::size_t chunk : {1u, 2u, 3u, 8u, 31u, 4096u}) {
    Report chunked = run_chunked(module, chunk);
    CHECK(same_canonical(whole, chunked));
  }
  for (std::uint32_t seed = 1; seed <= 24; ++seed) {
    Report chunked = run_chunked(module, 64, seed * 104729u + 7, true);
    CHECK(same_canonical(whole, chunked));
  }
}

void expect_same_error_across_chunks(const std::vector<std::uint8_t>& bytes,
                                     ErrorKind expected,
                                     std::uint64_t expected_offset) {
  Report whole = validate_vector(bytes);
  CHECK(!whole.ok);
  CHECK_EQ(static_cast<int>(whole.error), static_cast<int>(expected));
  if (expected_offset != static_cast<std::uint64_t>(-1)) {
    CHECK_EQ(whole.offset, expected_offset);
  }
  Report byte_by_byte = run_chunked(bytes, 1);
  CHECK(same_canonical(whole, byte_by_byte));
  Report burst = run_chunked(bytes, 4096);
  CHECK(same_canonical(whole, burst));
}

void test_known_error_offsets() {
  const auto good = hex_bytes(
      "0061736d010000000104016000000302010007050101660000"
      "0a0701050041011a0b");

  auto bad_magic = good;
  bad_magic[0] = 'x';
  expect_same_error_across_chunks(bad_magic, ErrorKind::BadMagic, 4);

  auto bad_version = good;
  bad_version[4] = 2;
  expect_same_error_across_chunks(bad_version, ErrorKind::BadVersion, 8);

  const std::vector<std::uint8_t> truncated_header = {0, 'a', 's'};
  expect_same_error_across_chunks(truncated_header, ErrorKind::UnexpectedEof, 3);

  const std::vector<std::uint8_t> truncated_section(good.begin(), good.begin() + 20);
  expect_same_error_across_chunks(truncated_section, ErrorKind::SectionTruncated, 20);

  auto unknown_section = good;
  unknown_section[8] = 0x99;
  expect_same_error_across_chunks(unknown_section, ErrorKind::UnknownSection, 10);

  auto bad_opcode = good;
  const std::size_t opcode_offset = 30;
  CHECK_EQ(good[opcode_offset], 0x41);
  bad_opcode[opcode_offset] = 0xff;
  expect_same_error_across_chunks(bad_opcode, ErrorKind::InvalidOpcode, 31);
}

void test_varint_and_body_errors() {
  Builder overflow_builder;
  overflow_builder.raw(header());
  overflow_builder.section(0x01, std::vector<std::uint8_t>{0xff, 0xff, 0xff, 0xff, 0x10});
  expect_same_error_across_chunks(overflow_builder.take(),
                                  ErrorKind::VarintOverflow, 15);

  Builder long_varint;
  long_varint.raw(header());
  long_varint.section(0x01, std::vector<std::uint8_t>{0x80, 0x80, 0x80, 0x80, 0x80, 0x00});
  const std::vector<std::uint8_t> long_bytes = long_varint.take();
  const Report long_report = validate_vector(long_bytes);
  CHECK(!long_report.ok);
  CHECK(long_report.error == ErrorKind::InvalidVarint ||
        long_report.error == ErrorKind::VarintOverflow);
  CHECK(same_canonical(long_report, run_chunked(long_bytes, 1)));
  CHECK(same_canonical(long_report, run_chunked(long_bytes, 7, 91, true)));

  auto module_with_body = [](const std::vector<std::uint8_t>& body) {
    Builder builder;
    builder.raw(header());
    builder.section(0x01, hex_bytes("01600000"));
    builder.section(0x03, hex_bytes("0100"));
    Builder code;
    code.leb(1);
    code.leb(body.size());
    code.raw(body);
    builder.section(0x0a, code.take());
    return builder.take();
  };

  expect_same_error_across_chunks(
      module_with_body({0x00, 0x02, 0x40, 0x0b}),
      ErrorKind::FunctionBodyError, static_cast<std::uint64_t>(-1));
  // The exact offset is body-end; assert chunk invariance and non-zero.
  const auto unbalanced = module_with_body({0x00, 0x02, 0x40, 0x0b});
  const Report unbalanced_whole = validate_vector(unbalanced);
  CHECK(!unbalanced_whole.ok);
  CHECK_EQ(unbalanced_whole.offset, 26u);
  CHECK(same_canonical(unbalanced_whole, run_chunked(unbalanced, 1)));

  const auto extra_end = module_with_body({0x00, 0x0b, 0x0b});
  expect_same_error_across_chunks(extra_end, ErrorKind::TrailingBytes,
                                  static_cast<std::uint64_t>(-1));

  const auto bad_label = module_with_body({0x00, 0x0c, 0x00, 0x0b});
  const Report bad_label_report = validate_vector(bad_label);
  CHECK(!bad_label_report.ok);
  CHECK(bad_label_report.error == ErrorKind::ControlStackError);
  CHECK(same_canonical(bad_label_report, run_chunked(bad_label, 1)));

  const auto bad_call = module_with_body({0x00, 0x10, 0x05, 0x0b});
  const Report bad_call_report = validate_vector(bad_call);
  CHECK(!bad_call_report.ok);
  CHECK(bad_call_report.error == ErrorKind::IndexOutOfRange);
  CHECK(same_canonical(bad_call_report, run_chunked(bad_call, 1)));

  const auto truncated_const = module_with_body({0x00, 0x41, 0x80});
  const Report truncated_report = validate_vector(truncated_const);
  CHECK(!truncated_report.ok);
  CHECK(same_canonical(truncated_report, run_chunked(truncated_const, 1)));
}

void test_mutation_stress() {
  const std::vector<std::uint8_t> base = read_file("tests/fixtures/rich.wasm");
  const std::vector<std::uint8_t> fallback = hex_bytes(
      "0061736d010000000104016000000302010007050101660000"
      "0a0701050041011a0b");
  const auto& source = base.empty() ? fallback : base;
  std::mt19937 rng(20261210);
  for (int case_index = 0; case_index < 500; ++case_index) {
    std::vector<std::uint8_t> mutated = source;
    const int mutations = 1 + rng() % 4;
    for (int m = 0; m < mutations; ++m) {
      const std::size_t position = rng() % mutated.size();
      if (rng() % 3 == 0 && mutated.size() > 8) {
        mutated.erase(mutated.begin() + static_cast<std::ptrdiff_t>(position));
      } else if (rng() % 5 == 0 && mutated.size() < 200000) {
        mutated.insert(mutated.begin() + static_cast<std::ptrdiff_t>(position),
                       static_cast<std::uint8_t>(rng() & 0xff));
      } else {
        mutated[position] = static_cast<std::uint8_t>(rng() & 0xff);
      }
    }
    Report whole = validate_vector(mutated);
    Report bytewise = run_chunked(mutated, 1);
    Report random_chunks = run_chunked(mutated, 31, rng(), true);
    CHECK(same_canonical(whole, bytewise));
    CHECK(same_canonical(whole, random_chunks));
    if (!same_canonical(whole, bytewise) || !same_canonical(whole, random_chunks)) {
      std::cerr << "mutation case " << case_index << " changed semantics\n";
      return;
    }
  }
}

}  // namespace

int main() {
  test_minimal_known_module();
  test_rich_fixture_chunk_equivalence();
  test_feature_fixture_chunk_equivalence();
  test_cross_package_manifest_and_references();
  test_known_error_offsets();
  test_varint_and_body_errors();
  test_mutation_stress();

  std::cout << "wasmflow tests: " << g_checks << " checks, " << g_failures
            << " failures\n";
  return g_failures == 0 ? 0 : 1;
}
