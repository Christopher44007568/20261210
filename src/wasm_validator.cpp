#include "validator_internal.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <utility>

namespace wasmflow {

using detail::Cursor;
using detail::ParseError;
using detail::State;

std::string error_code_name(ErrorKind kind) {
  switch (kind) {
    case ErrorKind::None: return "OK";
    case ErrorKind::UnexpectedEof: return "UNEXPECTED_EOF";
    case ErrorKind::BadMagic: return "BAD_MAGIC";
    case ErrorKind::BadVersion: return "BAD_VERSION";
    case ErrorKind::InvalidVarint: return "INVALID_VARINT";
    case ErrorKind::VarintOverflow: return "VARINT_OVERFLOW";
    case ErrorKind::SectionTruncated: return "SECTION_TRUNCATED";
    case ErrorKind::SectionLength: return "SECTION_LENGTH";
    case ErrorKind::UnknownSection: return "UNKNOWN_SECTION";
    case ErrorKind::InvalidUtf8: return "INVALID_UTF8";
    case ErrorKind::InvalidName: return "INVALID_NAME";
    case ErrorKind::InvalidType: return "INVALID_TYPE";
    case ErrorKind::InvalidLimits: return "INVALID_LIMITS";
    case ErrorKind::InvalidMutability: return "INVALID_MUTABILITY";
    case ErrorKind::InvalidImportKind: return "INVALID_IMPORT_KIND";
    case ErrorKind::InvalidExportKind: return "INVALID_EXPORT_KIND";
    case ErrorKind::DuplicateExport: return "DUPLICATE_EXPORT";
    case ErrorKind::IndexOutOfRange: return "INDEX_OUT_OF_RANGE";
    case ErrorKind::CountMismatch: return "COUNT_MISMATCH";
    case ErrorKind::InvalidOpcode: return "INVALID_OPCODE";
    case ErrorKind::InvalidImmediate: return "INVALID_IMMEDIATE";
    case ErrorKind::InvalidBlockType: return "INVALID_BLOCK_TYPE";
    case ErrorKind::ControlStackError: return "CONTROL_STACK_ERROR";
    case ErrorKind::FunctionBodyError: return "FUNCTION_BODY_ERROR";
    case ErrorKind::InvalidExpression: return "INVALID_EXPRESSION";
    case ErrorKind::TypeMismatch: return "TYPE_MISMATCH";
    case ErrorKind::TrailingBytes: return "TRAILING_BYTES";
    case ErrorKind::UnsupportedFeature: return "UNSUPPORTED_FEATURE";
    case ErrorKind::TooManyLocals: return "TOO_MANY_LOCALS";
  }
  return "UNKNOWN_ERROR";
}

namespace {

std::string json_escape(const std::string& value) {
  std::string result;
  result.reserve(value.size() + 8);
  for (unsigned char ch : value) {
    switch (ch) {
      case '"': result += "\\\""; break;
      case '\\': result += "\\\\"; break;
      case '\b': result += "\\b"; break;
      case '\f': result += "\\f"; break;
      case '\n': result += "\\n"; break;
      case '\r': result += "\\r"; break;
      case '\t': result += "\\t"; break;
      default:
        if (ch < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
          result += buffer;
        } else {
          result.push_back(static_cast<char>(ch));
        }
    }
  }
  return result;
}

}  // namespace

std::string report_to_json(const Report& report, bool pretty) {
  const std::string indent = pretty ? "  " : "";
  const std::string newline = pretty ? "\n" : "";
  std::string json;
  json.reserve(256 + report.imports.size() * 64 + report.exports.size() * 64 +
               report.custom_sections.size() * 64);
  json += '{';
  json += newline;
  auto field = [&](const std::string& name, const std::string& value, bool comma = true) {
    json += indent + "\"" + name + "\": " + value + (comma ? "," : "") + newline;
  };
  field("ok", report.ok ? "true" : "false");
  field("error_code", "\"" + json_escape(report.error_code) + "\"");
  field("message", "\"" + json_escape(report.message) + "\"");
  field("offset", std::to_string(report.offset));
  field("token_offset", std::to_string(report.token_offset));
  field("bytes_received", std::to_string(report.bytes_received));
  field("bytes_consumed", std::to_string(report.bytes_consumed));
  field("section_count", std::to_string(report.section_count));
  field("type_count", std::to_string(report.type_count));
  field("import_count", std::to_string(report.import_count));
  field("function_count", std::to_string(report.function_count));
  field("table_count", std::to_string(report.table_count));
  field("memory_count", std::to_string(report.memory_count));
  field("global_count", std::to_string(report.global_count));
  field("export_count", std::to_string(report.export_count));
  field("element_count", std::to_string(report.element_count));
  field("code_count", std::to_string(report.code_count));
  field("data_count", std::to_string(report.data_count));
  field("custom_section_count", std::to_string(report.custom_section_count));
  field("instruction_count", std::to_string(report.instruction_count));
  field("parser_bytes", std::to_string(report.parser_bytes));

  json += indent + "\"imports\": [";
  if (!report.imports.empty()) json += newline;
  for (std::size_t i = 0; i < report.imports.size(); ++i) {
    const ImportEntry& entry = report.imports[i];
    json += indent + "  {\"module\": \"" + json_escape(entry.module) +
            "\", \"name\": \"" + json_escape(entry.name) +
            "\", \"kind\": " + std::to_string(entry.kind) +
            ", \"index\": " + std::to_string(entry.index) + '}';
    json += (i + 1 == report.imports.size() ? "" : ",") + newline;
  }
  if (!report.imports.empty()) json += indent;
  json += "]," + newline;

  json += indent + "\"exports\": [";
  if (!report.exports.empty()) json += newline;
  for (std::size_t i = 0; i < report.exports.size(); ++i) {
    const ExportEntry& entry = report.exports[i];
    json += indent + "  {\"name\": \"" + json_escape(entry.name) +
            "\", \"kind\": " + std::to_string(entry.kind) +
            ", \"index\": " + std::to_string(entry.index) + '}';
    json += (i + 1 == report.exports.size() ? "" : ",") + newline;
  }
  if (!report.exports.empty()) json += indent;
  json += "]," + newline;

  json += indent + "\"custom_sections\": [";
  if (!report.custom_sections.empty()) json += newline;
  for (std::size_t i = 0; i < report.custom_sections.size(); ++i) {
    const CustomSectionInfo& section = report.custom_sections[i];
    json += indent + "  {\"name\": \"" + json_escape(section.name) +
            "\", \"offset\": " + std::to_string(section.offset) +
            ", \"size\": " + std::to_string(section.size) + '}';
    json += (i + 1 == report.custom_sections.size() ? "" : ",") + newline;
  }
  if (!report.custom_sections.empty()) json += indent;
  json += "]" + newline;
  json += '}';
  return json;
}

namespace detail {

bool valid_utf8(const std::uint8_t* bytes, std::size_t length,
                std::size_t& invalid_index) {
  std::size_t i = 0;
  while (i < length) {
    std::uint8_t first = bytes[i];
    std::size_t extra = 0;
    std::uint32_t codepoint = 0;
    if (first < 0x80) {
      ++i;
      continue;
    } else if ((first & 0xE0) == 0xC0) {
      extra = 1;
      codepoint = first & 0x1F;
    } else if ((first & 0xF0) == 0xE0) {
      extra = 2;
      codepoint = first & 0x0F;
    } else if ((first & 0xF8) == 0xF0) {
      extra = 3;
      codepoint = first & 0x07;
    } else {
      invalid_index = i;
      return false;
    }
    if (i + extra >= length) {
      invalid_index = i;
      return false;
    }
    for (std::size_t j = 1; j <= extra; ++j) {
      std::uint8_t continuation = bytes[i + j];
      if ((continuation & 0xC0) != 0x80) {
        invalid_index = i + j;
        return false;
      }
      codepoint = (codepoint << 6) | (continuation & 0x3F);
    }
    if ((extra == 1 && codepoint < 0x80) ||
        (extra == 2 && codepoint < 0x800) ||
        (extra == 3 && codepoint < 0x10000) ||
        codepoint > 0x10FFFF ||
        (codepoint >= 0xD800 && codepoint <= 0xDFFF)) {
      invalid_index = i;
      return false;
    }
    i += extra + 1;
  }
  invalid_index = length;
  return true;
}

bool is_value_type(std::uint8_t type) {
  switch (type) {
    case 0x7F: case 0x7E: case 0x7D: case 0x7C: case 0x7B:
    case 0x70: case 0x6F: case 0x6E: case 0x6D: case 0x6C:
    case 0x6B: case 0x6A: case 0x69: case 0x68:
      return true;
    default:
      return false;
  }
}

const char* value_type_name(std::uint8_t type) {
  switch (type) {
    case 0x7F: return "i32";
    case 0x7E: return "i64";
    case 0x7D: return "f32";
    case 0x7C: return "f64";
    case 0x7B: return "v128";
    case 0x70: return "funcref";
    case 0x6F: return "externref";
    case 0x6E: return "anyref";
    case 0x6D: return "eqref";
    case 0x6C: return "i31ref";
    case 0x6B: return "structref";
    case 0x6A: return "arrayref";
    case 0x69: return "nullref";
    case 0x68: return "nullexternref";
    default: return "unknown";
  }
}

bool Cursor::read_uleb32(std::uint32_t& value, ParseError& error) {
  std::uint64_t result = 0;
  unsigned shift = 0;
  for (int byte_index = 0; byte_index < 5; ++byte_index) {
    std::size_t start = pos;
    if (pos >= length) {
      error = ParseError(ErrorKind::InvalidVarint, base + pos, base + start,
                         "truncated unsigned LEB128");
      return false;
    }
    std::uint8_t byte = data[pos++];
    std::uint32_t payload = byte & 0x7Fu;
    if (byte_index == 4 && (payload & ~0x0Fu) != 0) {
      error = ParseError(ErrorKind::VarintOverflow, base + pos, base + start,
                         "u32 LEB128 value overflows 32 bits");
      return false;
    }
    result |= static_cast<std::uint64_t>(payload) << shift;
    if ((byte & 0x80u) == 0) {
      value = static_cast<std::uint32_t>(result);
      return true;
    }
    shift += 7;
  }
  error = ParseError(ErrorKind::InvalidVarint, base + pos, base + pos - 1,
                     "u32 LEB128 is too long");
  return false;
}

bool Cursor::read_uleb64(std::uint64_t& value, ParseError& error) {
  std::uint64_t result = 0;
  unsigned shift = 0;
  for (int byte_index = 0; byte_index < 10; ++byte_index) {
    std::size_t start = pos;
    if (pos >= length) {
      error = ParseError(ErrorKind::InvalidVarint, base + pos, base + start,
                         "truncated unsigned LEB128");
      return false;
    }
    std::uint8_t byte = data[pos++];
    std::uint64_t payload = byte & 0x7Fu;
    if (byte_index == 9 && (payload & ~0x01ULL) != 0) {
      error = ParseError(ErrorKind::VarintOverflow, base + pos, base + start,
                         "u64 LEB128 value overflows 64 bits");
      return false;
    }
    result |= payload << shift;
    if ((byte & 0x80u) == 0) {
      value = result;
      return true;
    }
    shift += 7;
  }
  error = ParseError(ErrorKind::InvalidVarint, base + pos, base + pos - 1,
                     "u64 LEB128 is too long");
  return false;
}

bool Cursor::read_sleb32(std::int32_t& value, ParseError& error) {
  std::uint64_t result = 0;
  unsigned shift = 0;
  for (int byte_index = 0; byte_index < 5; ++byte_index) {
    std::size_t start = pos;
    if (pos >= length) {
      error = ParseError(ErrorKind::InvalidVarint, base + pos, base + start,
                         "truncated signed LEB128");
      return false;
    }
    std::uint8_t byte = data[pos++];
    std::uint32_t payload = byte & 0x7Fu;
    if (byte_index == 4 && (payload & ~0x0Fu) != 0) {
      error = ParseError(ErrorKind::VarintOverflow, base + pos, base + start,
                         "s32 LEB128 value overflows 32 bits");
      return false;
    }
    result |= static_cast<std::uint64_t>(payload) << shift;
    if ((byte & 0x80u) == 0) {
      if (byte_index < 4 && (payload & 0x40u) != 0) {
        result |= ~((1ULL << (shift + 7)) - 1ULL);
      } else if (byte_index == 4 && (payload & 0x08u) != 0) {
        result |= 0xffffffff00000000ULL;
      }
      std::int64_t signed_value;
      std::memcpy(&signed_value, &result, sizeof(signed_value));
      value = static_cast<std::int32_t>(signed_value);
      return true;
    }
    shift += 7;
  }
  error = ParseError(ErrorKind::InvalidVarint, base + pos, base + pos - 1,
                     "s32 LEB128 is too long");
  return false;
}

bool Cursor::read_sleb64(std::int64_t& value, ParseError& error) {
  std::uint64_t result = 0;
  unsigned shift = 0;
  for (int byte_index = 0; byte_index < 10; ++byte_index) {
    std::size_t start = pos;
    if (pos >= length) {
      error = ParseError(ErrorKind::InvalidVarint, base + pos, base + start,
                         "truncated signed LEB128");
      return false;
    }
    std::uint8_t byte = data[pos++];
    std::uint64_t payload = byte & 0x7Fu;
    if (byte_index == 9 && (payload & ~0x01ULL) != 0) {
      error = ParseError(ErrorKind::VarintOverflow, base + pos, base + start,
                         "s64 LEB128 value overflows 64 bits");
      return false;
    }
    result |= payload << shift;
    if ((byte & 0x80u) == 0) {
      if (byte_index < 9 && (payload & 0x40u) != 0) {
        result |= ~((1ULL << (shift + 7)) - 1ULL);
      }
      std::memcpy(&value, &result, sizeof(value));
      return true;
    }
    shift += 7;
  }
  error = ParseError(ErrorKind::InvalidVarint, base + pos, base + pos - 1,
                     "s64 LEB128 is too long");
  return false;
}

bool Cursor::read_name(std::string& value, ParseError& error) {
  std::uint32_t name_length = 0;
  std::size_t length_start = pos;
  if (!read_uleb32(name_length, error)) return false;
  if (static_cast<std::size_t>(name_length) > this->length - pos) {
    error = ParseError(ErrorKind::InvalidName, base + name_length,
                       base + length_start,
                       "name length extends past section");
    return false;
  }
  std::size_t name_start = pos;
  std::size_t invalid = 0;
  if (!valid_utf8(data + pos, name_length, invalid)) {
    error = ParseError(ErrorKind::InvalidUtf8,
                       base + name_start + invalid,
                       base + name_start + invalid, "name is not valid UTF-8");
    return false;
  }
  value.assign(reinterpret_cast<const char*>(data + pos), name_length);
  pos += name_length;
  return true;
}

bool Cursor::read_value_type(std::uint8_t& value, ParseError& error) {
  std::size_t start = pos;
  std::uint8_t type = read_u8(error);
  if (error.kind != ErrorKind::None) return false;
  if (!is_value_type(type)) {
    error = ParseError(ErrorKind::InvalidType, base + pos, base + start,
                       std::string("unknown value type 0x") +
                           [type] { char buf[4]; std::snprintf(buf, sizeof(buf), "%02x", type); return std::string(buf); }());
    return false;
  }
  value = type;
  return true;
}

void State::fail(const ParseError& error) {
  if (failed) return;
  failed = true;
  report.ok = false;
  report.error = error.kind;
  report.error_code = error_code_name(error.kind);
  report.message = error.message;
  report.offset = error.offset;
  report.token_offset = error.token_offset;
  report.parser_bytes = estimated_bytes();
}

void State::compact_consumed() {
  if (head == 0) return;
  buffer.erase(buffer.begin(), buffer.begin() + static_cast<std::ptrdiff_t>(head));
  origin += head;
  head = 0;
}

bool State::parse_limits(Cursor& cursor, Limits& limits, ParseError& error) {
  std::size_t flags_start = cursor.pos;
  std::uint8_t flags = cursor.read_u8(error);
  if (error.kind != ErrorKind::None) return false;
  if ((flags & 0xF8u) != 0) {
    error = ParseError(ErrorKind::InvalidLimits, cursor.base + cursor.pos,
                       cursor.base + flags_start, "invalid limits flags");
    return false;
  }
  limits.flags = flags;
  limits.has_max = (flags & 0x01u) != 0;
  limits.shared = (flags & 0x02u) != 0;
  limits.memory64 = (flags & 0x04u) != 0;
  if (limits.shared && !limits.has_max) {
    error = ParseError(ErrorKind::InvalidLimits, cursor.base + cursor.pos,
                      cursor.base + flags_start, "shared limits must include a maximum");
    return false;
  }
  if (limits.memory64) {
    if (!cursor.read_uleb64(limits.min, error)) return false;
    if (limits.has_max && !cursor.read_uleb64(limits.max, error)) return false;
  } else {
    std::uint32_t minimum = 0;
    if (!cursor.read_uleb32(minimum, error)) return false;
    limits.min = minimum;
    if (limits.has_max) {
      std::uint32_t maximum = 0;
      if (!cursor.read_uleb32(maximum, error)) return false;
      limits.max = maximum;
    }
  }
  if (limits.has_max && limits.min > limits.max) {
    error = ParseError(ErrorKind::InvalidLimits, cursor.offset(),
                       cursor.base + flags_start, "limits minimum exceeds maximum");
    return false;
  }
  return true;
}

bool State::parse_const_expr(Cursor& cursor, ParseError& error,
                            std::uint64_t instruction_limit) {
  (void)instruction_limit;
  while (!cursor.eof()) {
    std::size_t opcode_start = cursor.pos;
    std::uint8_t opcode = cursor.read_u8(error);
    if (error.kind != ErrorKind::None) return false;
    switch (opcode) {
      case 0x0B:
        return true;
      case 0x41: {
        std::int32_t value;
        if (!cursor.read_sleb32(value, error)) return false;
        break;
      }
      case 0x42: {
        std::int64_t value;
        if (!cursor.read_sleb64(value, error)) return false;
        break;
      }
      case 0x43:
        if (!cursor.need(4, error)) return false;
        cursor.pos += 4;
        break;
      case 0x44:
        if (!cursor.need(8, error)) return false;
        cursor.pos += 8;
        break;
      case 0xD0: {
        std::uint8_t type;
        if (!cursor.read_value_type(type, error)) return false;
        break;
      }
      case 0xD2: {
        std::uint32_t index;
        if (!cursor.read_uleb32(index, error)) return false;
        if (index >= function_type_by_index.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + opcode_start, "ref.func index out of range");
          return false;
        }
        break;
      }
      case 0x23: {
        std::uint32_t index;
        if (!cursor.read_uleb32(index, error)) return false;
        if (index >= globals.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + opcode_start, "global.get index out of range");
          return false;
        }
        if (globals[index].mutability != 0) {
          error = ParseError(ErrorKind::InvalidExpression, cursor.offset(),
                             cursor.base + opcode_start,
                             "constant expression cannot reference a mutable global");
          return false;
        }
        break;
      }
      case 0xFC: {
        std::uint32_t subop;
        if (!cursor.read_uleb32(subop, error)) return false;
        if (subop == 0x00 || subop == 0x01) {
          std::uint32_t data_index;
          if (!cursor.read_uleb32(data_index, error)) return false;
          if (subop == 0x00) {
            std::uint32_t memory_index;
            if (!cursor.read_uleb32(memory_index, error)) return false;
          }
        } else {
          error = ParseError(ErrorKind::InvalidExpression, cursor.offset(),
                             cursor.base + opcode_start, "unsupported constant expression opcode");
          return false;
        }
        break;
      }
      default:
        if (opcode >= 0x45 && opcode <= 0xc4) {
          break;
        }
        error = ParseError(ErrorKind::InvalidExpression, cursor.offset(),
                           cursor.base + opcode_start, "opcode is not allowed in constant expression");
        return false;
    }
    if (opcode >= 0x45 && opcode <= 0xc4) {
      continue;
    }
  }
  error = ParseError(ErrorKind::InvalidExpression, cursor.base + cursor.length,
                     cursor.base + cursor.pos, "constant expression is missing END");
  return false;
}

std::size_t State::estimated_bytes() const {
  std::size_t total = buffer.capacity() + sizeof(*this);
  for (const FunctionType& type : types) {
    total += type.params.capacity() + type.results.capacity();
  }
  total += function_type_by_index.capacity() * sizeof(std::uint32_t);
  total += tables.capacity() * sizeof(TableType);
  total += memories.capacity() * sizeof(MemoryType);
  total += globals.capacity() * sizeof(GlobalType);
  for (const std::string& name : export_names) total += name.capacity();
  for (const ImportEntry& entry : report.imports) {
    total += entry.module.capacity() + entry.name.capacity() + sizeof(entry);
  }
  for (const ExportEntry& entry : report.exports) total += entry.name.capacity() + sizeof(entry);
  for (const CustomSectionInfo& section : report.custom_sections) {
    total += section.name.capacity() + sizeof(section);
  }
  total += pending_data_references.capacity() * sizeof(PendingDataReference);
  return total;
}

}  // namespace detail

Validator::Validator() : state_(std::make_unique<State>()) {}
Validator::~Validator() = default;

void Validator::reset() { state_ = std::make_unique<State>(); }

bool Validator::feed(const std::uint8_t* data, std::size_t length) {
  if (state_->failed) return false;
  if (length != 0) {
    state_->buffer.insert(state_->buffer.end(), data, data + length);
    state_->delivered += length;
    state_->report.bytes_received = state_->delivered;
  }
  return state_->run(false);
}

bool Validator::finish() {
  if (state_->failed) return false;
  if (!state_->run(true)) return false;
  return state_->finalize();
}

const Report& Validator::report() const { return state_->report; }
std::size_t Validator::retained_bytes() const { return state_->buffer.size(); }

Report validate_bytes(const std::uint8_t* data, std::size_t length) {
  Validator validator;
  if (!validator.feed(data, length)) return validator.report();
  if (!validator.finish()) return validator.report();
  return validator.report();
}

Report validate_vector(const std::vector<std::uint8_t>& bytes) {
  return validate_bytes(bytes.data(), bytes.size());
}

}  // namespace wasmflow
