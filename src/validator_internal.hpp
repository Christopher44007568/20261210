#ifndef WASMFLOW_VALIDATOR_INTERNAL_HPP
#define WASMFLOW_VALIDATOR_INTERNAL_HPP

#include "wasmflow/wasm_validator.hpp"

#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace wasmflow::detail {

struct ParseError {
  ErrorKind kind = ErrorKind::None;
  std::uint64_t offset = 0;
  std::uint64_t token_offset = 0;
  std::string message;

  ParseError() = default;
  ParseError(ErrorKind error_kind, std::uint64_t error_offset,
             std::string error_message, std::uint64_t start_offset = 0)
      : kind(error_kind),
        offset(error_offset),
        token_offset(start_offset != 0 ? start_offset : error_offset),
        message(std::move(error_message)) {}
  ParseError(ErrorKind error_kind, std::uint64_t error_offset,
             std::uint64_t token_start, std::string error_message)
      : kind(error_kind),
        offset(error_offset),
        token_offset(token_start != 0 ? token_start : error_offset),
        message(std::move(error_message)) {}
};

struct Cursor {
  const std::uint8_t* data;
  std::size_t length;
  std::uint64_t base;
  std::size_t pos = 0;

  Cursor(const std::uint8_t* bytes, std::size_t size, std::uint64_t absolute_base)
      : data(bytes), length(size), base(absolute_base) {}

  std::uint64_t offset() const { return base + pos; }
  bool eof() const { return pos >= length; }
  bool available(std::size_t count) const { return pos + count <= length; }

  bool need(std::size_t count, ParseError& error,
           ErrorKind kind = ErrorKind::UnexpectedEof) {
    if (!available(count)) {
      error = ParseError(kind, base + length, base + pos,
                         "unexpected end of section payload");
      return false;
    }
    return true;
  }

  std::uint8_t read_u8(ParseError& error) {
    if (!need(1, error)) return 0;
    return data[pos++];
  }

  bool read_u8(std::uint8_t& value, ParseError& error) {
    if (!need(1, error)) return false;
    value = data[pos++];
    return true;
  }

  bool read_uleb32(std::uint32_t& value, ParseError& error);
  bool read_uleb64(std::uint64_t& value, ParseError& error);
  bool read_sleb32(std::int32_t& value, ParseError& error);
  bool read_sleb64(std::int64_t& value, ParseError& error);
  bool read_name(std::string& value, ParseError& error);
  bool read_value_type(std::uint8_t& value, ParseError& error);
};

bool valid_utf8(const std::uint8_t* bytes, std::size_t length,
                std::size_t& invalid_index);
bool is_value_type(std::uint8_t type);
const char* value_type_name(std::uint8_t type);

struct FunctionType {
  std::vector<std::uint8_t> params;
  std::vector<std::uint8_t> results;
};

struct Limits {
  std::uint64_t min = 0;
  std::uint64_t max = 0;
  std::uint8_t flags = 0;
  bool has_max = false;
  bool shared = false;
  bool memory64 = false;
};

struct TableType {
  std::uint8_t element_type = 0x70;
  Limits limits;
};

struct MemoryType {
  Limits limits;
};

struct GlobalType {
  std::uint8_t type = 0x7f;
  std::uint8_t mutability = 0;
};

struct LocalGroup {
  std::uint32_t count = 0;
  std::uint8_t type = 0;
};

struct PendingDataReference {
  std::uint64_t offset;
  std::uint32_t index;
};

struct State {
  Report report;
  std::vector<FunctionType> types;
  std::vector<std::uint32_t> function_type_by_index;
  std::uint32_t imported_function_count = 0;
  std::vector<TableType> tables;
  std::vector<MemoryType> memories;
  std::vector<GlobalType> globals;
  std::vector<std::string> export_names;
  std::uint32_t data_count_declared = 0xffffffffu;
  std::uint32_t element_section_count = 0;
  std::uint32_t data_section_count = 0;
  std::uint32_t tag_count = 0;
  std::vector<PendingDataReference> pending_data_references;

  std::uint64_t type_section_offset = 0;
  std::uint64_t function_section_offset = 0;
  std::uint64_t code_section_offset = 0;
  std::uint64_t code_count_offset = 0;
  std::uint64_t data_count_section_offset = 0;
  std::uint64_t data_section_offset = 0;

  bool header_done = false;
  bool failed = false;

  std::vector<std::uint8_t> buffer;
  std::size_t head = 0;
  std::uint64_t origin = 0;
  std::uint64_t delivered = 0;

  void fail(const ParseError& error);
  bool run(bool final_block);
  void compact_consumed();
  bool parse_section(std::uint8_t section_id, Cursor& payload,
                     std::uint64_t section_id_offset, ParseError& error);
  bool parse_custom(Cursor& cursor, std::uint64_t id_offset, ParseError& error);
  bool parse_type_section(Cursor& cursor, ParseError& error);
  bool parse_import_section(Cursor& cursor, ParseError& error);
  bool parse_function_section(Cursor& cursor, ParseError& error);
  bool parse_table_section(Cursor& cursor, ParseError& error);
  bool parse_memory_section(Cursor& cursor, ParseError& error);
  bool parse_global_section(Cursor& cursor, ParseError& error);
  bool parse_export_section(Cursor& cursor, ParseError& error);
  bool parse_start_section(Cursor& cursor, ParseError& error);
  bool parse_element_section(Cursor& cursor, ParseError& error);
  bool parse_code_section(Cursor& cursor, ParseError& error);
  bool parse_data_section(Cursor& cursor, ParseError& error);
  bool parse_data_count_section(Cursor& cursor, ParseError& error);
  bool parse_tag_section(Cursor& cursor, ParseError& error);

  bool parse_limits(Cursor& cursor, Limits& limits, ParseError& error);
  bool parse_const_expr(Cursor& cursor, ParseError& error,
                        std::uint64_t instruction_limit = 4096);
  bool parse_function_body(const Cursor& body, std::uint32_t function_index,
                           ParseError& error);
  bool finalize();
  std::size_t estimated_bytes() const;
};

}  // namespace wasmflow::detail

#endif
