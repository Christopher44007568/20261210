#ifndef WASMFLOW_WASM_VALIDATOR_HPP
#define WASMFLOW_WASM_VALIDATOR_HPP

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace wasmflow {

namespace detail {
struct State;
}  // namespace detail

enum class ErrorKind {
  None = 0,
  UnexpectedEof,
  BadMagic,
  BadVersion,
  InvalidVarint,
  VarintOverflow,
  SectionTruncated,
  SectionLength,
  UnknownSection,
  InvalidUtf8,
  InvalidName,
  InvalidType,
  InvalidLimits,
  InvalidMutability,
  InvalidImportKind,
  InvalidExportKind,
  DuplicateExport,
  IndexOutOfRange,
  CountMismatch,
  InvalidOpcode,
  InvalidImmediate,
  InvalidBlockType,
  ControlStackError,
  FunctionBodyError,
  InvalidExpression,
  TypeMismatch,
  TrailingBytes,
  UnsupportedFeature,
  TooManyLocals
};

struct ImportEntry {
  std::string module;
  std::string name;
  std::uint8_t kind = 0;
  std::uint32_t index = 0;
};

struct ExportEntry {
  std::string name;
  std::uint8_t kind = 0;
  std::uint32_t index = 0;
};

struct CustomSectionInfo {
  std::string name;
  std::uint64_t offset = 0;
  std::uint32_t size = 0;
};

inline bool operator==(const ImportEntry& left, const ImportEntry& right) {
  return left.module == right.module && left.name == right.name &&
         left.kind == right.kind && left.index == right.index;
}

inline bool operator==(const ExportEntry& left, const ExportEntry& right) {
  return left.name == right.name && left.kind == right.kind &&
         left.index == right.index;
}

inline bool operator==(const CustomSectionInfo& left,
                       const CustomSectionInfo& right) {
  return left.name == right.name && left.offset == right.offset &&
         left.size == right.size;
}

struct Report {
  bool ok = false;
  ErrorKind error = ErrorKind::None;
  std::string error_code = "OK";
  std::string message;
  std::uint64_t offset = 0;
  std::uint64_t token_offset = 0;
  std::uint64_t bytes_received = 0;
  std::uint64_t bytes_consumed = 0;
  std::uint64_t section_count = 0;
  std::uint64_t custom_section_count = 0;
  std::uint64_t type_count = 0;
  std::uint64_t import_count = 0;
  std::uint64_t function_count = 0;
  std::uint64_t table_count = 0;
  std::uint64_t memory_count = 0;
  std::uint64_t global_count = 0;
  std::uint64_t export_count = 0;
  std::uint64_t element_count = 0;
  std::uint64_t code_count = 0;
  std::uint64_t data_count = 0;
  std::uint64_t data_count_declared = 0;
  std::uint64_t instruction_count = 0;
  std::uint64_t parser_bytes = 0;
  std::vector<ImportEntry> imports;
  std::vector<ExportEntry> exports;
  std::vector<CustomSectionInfo> custom_sections;
};

class Validator {
public:
  Validator();
  ~Validator();

  Validator(const Validator&) = delete;
  Validator& operator=(const Validator&) = delete;

  bool feed(const std::uint8_t* data, std::size_t length);
  bool feed(const std::vector<std::uint8_t>& chunk) {
    return feed(chunk.data(), chunk.size());
  }
  bool finish();
  void reset();

  const Report& report() const;
  std::size_t retained_bytes() const;

private:
  std::unique_ptr<detail::State> state_;
};

Report validate_bytes(const std::uint8_t* data, std::size_t length);
Report validate_vector(const std::vector<std::uint8_t>& bytes);
std::string error_code_name(ErrorKind kind);
std::string report_to_json(const Report& report, bool pretty = false);

}  // namespace wasmflow

#endif
