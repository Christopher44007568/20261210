#include "validator_internal.hpp"

#include <algorithm>
#include <cstring>
#include <exception>
#include <utility>

namespace wasmflow::detail {

bool State::run(bool final_block) {
  if (failed) return false;
  try {
    for (;;) {
      if (!header_done) {
        if (buffer.size() < 8) {
          if (final_block) {
            fail(ParseError(ErrorKind::UnexpectedEof, delivered, delivered,
                            "truncated WebAssembly header"));
            return false;
          }
          return true;
        }
        if (std::memcmp(buffer.data(), "\0asm", 4) != 0) {
          fail(ParseError(ErrorKind::BadMagic, origin + 4, origin,
                           "bad WebAssembly magic value"));
          return false;
        }
        std::uint16_t version =
            static_cast<std::uint16_t>(buffer[4] | (buffer[5] << 8));
        if (version != 1) {
          fail(ParseError(ErrorKind::BadVersion, origin + 8, origin + 4,
                          "unsupported WebAssembly version"));
          return false;
        }
        header_done = true;
        head = 8;
        compact_consumed();
        report.bytes_consumed = origin;
        continue;
      }

      if (buffer.empty()) {
        report.bytes_consumed = delivered;
        return true;
      }

      Cursor header_cursor(buffer.data(), buffer.size(), origin);
      ParseError header_error;
      std::uint8_t section_id = 0;
      if (!header_cursor.read_u8(section_id, header_error)) {
        if (final_block) fail(header_error);
        return !final_block;
      }

      std::uint32_t section_size = 0;
      if (!header_cursor.read_uleb32(section_size, header_error)) {
        if (final_block) {
          fail(header_error);
          return false;
        }
        return true;
      }

      const std::uint64_t payload_absolute = header_cursor.base + header_cursor.pos;
      const std::size_t payload_index = header_cursor.pos;
      const std::uint64_t section_end_index =
          static_cast<std::uint64_t>(payload_index) + section_size;
      if (section_end_index > buffer.size()) {
        if (final_block) {
          fail(ParseError(ErrorKind::SectionTruncated, payload_absolute,
                          payload_absolute,
                          "section length extends past end of module"));
          return false;
        }
        return true;
      }

      ParseError section_error;
      Cursor payload(buffer.data() + payload_index, section_size,
                     payload_absolute);
      const std::uint64_t section_id_absolute = origin;
      if (!parse_section(section_id, payload, section_id_absolute,
                         section_error)) {
        fail(section_error);
        return false;
      }
      if (payload.pos != section_size) {
        fail(ParseError(ErrorKind::TrailingBytes,
                        payload.base + payload.pos, payload.base + payload.pos,
                        "trailing bytes at end of section"));
        return false;
      }

      head = static_cast<std::size_t>(section_end_index);
      compact_consumed();
      report.section_count += 1;
      report.bytes_consumed = origin;
    }
  } catch (const std::exception& exception) {
    fail(ParseError(ErrorKind::UnsupportedFeature, delivered, delivered,
                    std::string("parser exception: ") + exception.what()));
    return false;
  }
}

bool State::parse_section(std::uint8_t section_id, Cursor& payload,
                          std::uint64_t section_id_offset,
                          ParseError& error) {
  switch (section_id) {
    case 0:
      report.custom_section_count += 1;
      return parse_custom(payload, section_id_offset, error);
    case 1:
      type_section_offset = section_id_offset;
      return parse_type_section(payload, error);
    case 2:
      return parse_import_section(payload, error);
    case 3:
      function_section_offset = section_id_offset;
      return parse_function_section(payload, error);
    case 4:
      return parse_table_section(payload, error);
    case 5:
      return parse_memory_section(payload, error);
    case 6:
      return parse_global_section(payload, error);
    case 7:
      return parse_export_section(payload, error);
    case 8:
      return parse_start_section(payload, error);
    case 9:
      return parse_element_section(payload, error);
    case 10:
      code_section_offset = section_id_offset;
      return parse_code_section(payload, error);
    case 11:
      data_section_offset = section_id_offset;
      return parse_data_section(payload, error);
    case 12:
      data_count_section_offset = section_id_offset;
      return parse_data_count_section(payload, error);
    case 13:
      return parse_tag_section(payload, error);
    default:
      error = ParseError(ErrorKind::UnknownSection, payload.base,
                         section_id_offset,
                         "unknown WebAssembly section id " +
                             std::to_string(section_id));
      return false;
  }
}

bool State::parse_custom(Cursor& cursor, std::uint64_t id_offset,
                         ParseError& error) {
  std::string name;
  if (!cursor.read_name(name, error)) return false;
  CustomSectionInfo info;
  info.name = std::move(name);
  info.offset = id_offset;
  info.size = static_cast<std::uint32_t>(cursor.length);
  cursor.pos = cursor.length;
  report.custom_sections.push_back(std::move(info));
  return true;
}

bool State::parse_type_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  report.type_count = count;
  types.reserve(std::min<std::size_t>(count, 1024));
  for (std::uint32_t index = 0; index < count; ++index) {
    std::size_t form_start = cursor.pos;
    std::uint8_t form = cursor.read_u8(error);
    if (error.kind != ErrorKind::None) return false;
    if (form != 0x60) {
      error = ParseError(ErrorKind::InvalidType, cursor.offset(),
                         cursor.base + form_start,
                         "expected function type form 0x60");
      return false;
    }
    FunctionType type;
    std::uint32_t parameter_count = 0;
    if (!cursor.read_uleb32(parameter_count, error)) return false;
    for (std::uint32_t i = 0; i < parameter_count; ++i) {
      std::uint8_t value_type = 0;
      if (!cursor.read_value_type(value_type, error)) return false;
      type.params.push_back(value_type);
    }
    std::uint32_t result_count = 0;
    if (!cursor.read_uleb32(result_count, error)) return false;
    for (std::uint32_t i = 0; i < result_count; ++i) {
      std::uint8_t value_type = 0;
      if (!cursor.read_value_type(value_type, error)) return false;
      type.results.push_back(value_type);
    }
    types.push_back(std::move(type));
  }
  return true;
}

bool State::parse_import_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  std::vector<ImportEntry> entries;
  entries.reserve(std::min<std::size_t>(count, 1024));
  std::vector<std::uint32_t> function_types;
  std::vector<TableType> new_tables;
  std::vector<MemoryType> new_memories;
  std::vector<GlobalType> new_globals;
  std::uint32_t new_function_count = 0;

  for (std::uint32_t index = 0; index < count; ++index) {
    ImportEntry entry;
    if (!cursor.read_name(entry.module, error)) return false;
    if (!cursor.read_name(entry.name, error)) return false;
    std::size_t kind_start = cursor.pos;
    if (!cursor.read_u8(entry.kind, error)) return false;
    switch (entry.kind) {
      case 0x00: {
        std::uint32_t type_index = 0;
        std::size_t index_start = cursor.pos;
        if (!cursor.read_uleb32(type_index, error)) return false;
        if (type_index >= types.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + index_start,
                             "imported function type index is out of range");
          return false;
        }
        entry.index = imported_function_count + new_function_count;
        function_types.push_back(type_index);
        ++new_function_count;
        break;
      }
      case 0x01: {
        TableType table;
        if (!cursor.read_value_type(table.element_type, error)) return false;
        if (!parse_limits(cursor, table.limits, error)) return false;
        entry.index = static_cast<std::uint32_t>(tables.size() + new_tables.size());
        new_tables.push_back(std::move(table));
        break;
      }
      case 0x02: {
        MemoryType memory;
        if (!parse_limits(cursor, memory.limits, error)) return false;
        entry.index = static_cast<std::uint32_t>(memories.size() + new_memories.size());
        new_memories.push_back(std::move(memory));
        break;
      }
      case 0x03: {
        GlobalType global;
        if (!cursor.read_value_type(global.type, error)) return false;
        if (!cursor.read_u8(global.mutability, error)) return false;
        if (global.mutability > 1) {
          error = ParseError(ErrorKind::InvalidMutability, cursor.offset(),
                             cursor.base + cursor.pos - 1,
                             "global mutability must be 0 or 1");
          return false;
        }
        entry.index = static_cast<std::uint32_t>(globals.size() + new_globals.size());
        new_globals.push_back(global);
        break;
      }
      case 0x04: {
        std::uint8_t attribute = 0;
        std::uint32_t type_index = 0;
        if (!cursor.read_u8(attribute, error)) return false;
        if (!cursor.read_uleb32(type_index, error)) return false;
        if (type_index >= types.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + kind_start,
                             "imported tag type index is out of range");
          return false;
        }
        entry.index = tag_count;
        ++tag_count;
        break;
      }
      default:
        error = ParseError(ErrorKind::InvalidImportKind, cursor.offset(),
                           cursor.base + kind_start,
                           "unknown import kind " + std::to_string(entry.kind));
        return false;
    }
    entries.push_back(std::move(entry));
  }

  report.imports.insert(report.imports.end(),
                       std::make_move_iterator(entries.begin()),
                       std::make_move_iterator(entries.end()));
  function_type_by_index.insert(function_type_by_index.end(),
                                function_types.begin(), function_types.end());
  tables.insert(tables.end(), std::make_move_iterator(new_tables.begin()),
                std::make_move_iterator(new_tables.end()));
  memories.insert(memories.end(), std::make_move_iterator(new_memories.begin()),
                  std::make_move_iterator(new_memories.end()));
  globals.insert(globals.end(), new_globals.begin(), new_globals.end());
  imported_function_count += new_function_count;
  report.import_count = report.imports.size();
  return true;
}

bool State::parse_function_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  report.function_count = count;
  function_type_by_index.reserve(function_type_by_index.size() +
                                 std::min<std::size_t>(count, 1024));
  for (std::uint32_t index = 0; index < count; ++index) {
    std::size_t index_start = cursor.pos;
    std::uint32_t type_index = 0;
    if (!cursor.read_uleb32(type_index, error)) return false;
    if (type_index >= types.size()) {
      error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                         cursor.base + index_start,
                         "function type index is out of range");
      return false;
    }
    function_type_by_index.push_back(type_index);
  }
  return true;
}

bool State::parse_table_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  report.table_count = count;
  tables.reserve(tables.size() + std::min<std::size_t>(count, 1024));
  for (std::uint32_t index = 0; index < count; ++index) {
    TableType table;
    if (!cursor.read_value_type(table.element_type, error)) return false;
    if (!parse_limits(cursor, table.limits, error)) return false;
    tables.push_back(std::move(table));
  }
  return true;
}

bool State::parse_memory_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  report.memory_count = count;
  memories.reserve(memories.size() + std::min<std::size_t>(count, 1024));
  for (std::uint32_t index = 0; index < count; ++index) {
    MemoryType memory;
    if (!parse_limits(cursor, memory.limits, error)) return false;
    memories.push_back(std::move(memory));
  }
  return true;
}

bool State::parse_global_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  report.global_count = count;
  globals.reserve(globals.size() + std::min<std::size_t>(count, 1024));
  for (std::uint32_t index = 0; index < count; ++index) {
    GlobalType global;
    if (!cursor.read_value_type(global.type, error)) return false;
    if (!cursor.read_u8(global.mutability, error)) return false;
    if (global.mutability > 1) {
      error = ParseError(ErrorKind::InvalidMutability, cursor.offset(),
                         cursor.base + cursor.pos - 1,
                         "global mutability must be 0 or 1");
      return false;
    }
    if (!parse_const_expr(cursor, error, 4096)) return false;
    globals.push_back(global);
  }
  return true;
}

bool State::parse_export_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  std::vector<ExportEntry> entries;
  std::vector<std::string> names;
  entries.reserve(std::min<std::size_t>(count, 1024));
  names.reserve(std::min<std::size_t>(count, 1024));
  for (std::uint32_t index = 0; index < count; ++index) {
    ExportEntry entry;
    if (!cursor.read_name(entry.name, error)) return false;
    if (std::find(export_names.begin(), export_names.end(), entry.name) !=
            export_names.end() ||
        std::find(names.begin(), names.end(), entry.name) != names.end()) {
      error = ParseError(ErrorKind::DuplicateExport, cursor.offset(),
                         cursor.base + cursor.pos,
                         "duplicate export name \"" + entry.name + "\"");
      return false;
    }
    std::size_t kind_start = cursor.pos;
    if (!cursor.read_u8(entry.kind, error)) return false;
    std::size_t index_start = cursor.pos;
    if (!cursor.read_uleb32(entry.index, error)) return false;
    switch (entry.kind) {
      case 0x00:
        if (entry.index >= function_type_by_index.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + index_start,
                             "exported function index is out of range");
          return false;
        }
        break;
      case 0x01:
        if (entry.index >= tables.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + index_start,
                             "exported table index is out of range");
          return false;
        }
        break;
      case 0x02:
        if (entry.index >= memories.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + index_start,
                             "exported memory index is out of range");
          return false;
        }
        break;
      case 0x03:
        if (entry.index >= globals.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + index_start,
                             "exported global index is out of range");
          return false;
        }
        break;
      case 0x04:
        break;
      default:
        error = ParseError(ErrorKind::InvalidExportKind, cursor.offset(),
                           cursor.base + kind_start,
                           "unknown export kind " + std::to_string(entry.kind));
        return false;
    }
    names.push_back(entry.name);
    entries.push_back(std::move(entry));
  }
  report.exports.insert(report.exports.end(),
                        std::make_move_iterator(entries.begin()),
                        std::make_move_iterator(entries.end()));
  export_names.insert(export_names.end(), std::make_move_iterator(names.begin()),
                      std::make_move_iterator(names.end()));
  report.export_count = report.exports.size();
  return true;
}

bool State::parse_start_section(Cursor& cursor, ParseError& error) {
  std::size_t index_start = cursor.pos;
  std::uint32_t function_index = 0;
  if (!cursor.read_uleb32(function_index, error)) return false;
  if (function_index >= function_type_by_index.size()) {
    error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                       cursor.base + index_start, "start function index out of range");
    return false;
  }
  const FunctionType& type = types[function_type_by_index[function_index]];
  if (!type.params.empty() || !type.results.empty()) {
    error = ParseError(ErrorKind::TypeMismatch, cursor.offset(),
                       cursor.base + index_start,
                       "start function must have type () -> ()");
    return false;
  }
  return true;
}

bool State::parse_element_section(Cursor& cursor, ParseError& error) {
  std::uint32_t segment_count = 0;
  if (!cursor.read_uleb32(segment_count, error)) return false;
  report.element_count = segment_count;
  element_section_count = segment_count;
  for (std::uint32_t segment = 0; segment < segment_count; ++segment) {
    std::size_t flags_start = cursor.pos;
    std::uint32_t flags = 0;
    if (!cursor.read_uleb32(flags, error)) return false;
    std::uint32_t table_index = 0;
    if (flags == 2 || flags == 6) {
      std::size_t index_start = cursor.pos;
      if (!cursor.read_uleb32(table_index, error)) return false;
      if (table_index >= tables.size()) {
        error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                           cursor.base + index_start, "element table index out of range");
        return false;
      }
    }
    if (flags == 0 || flags == 2 || flags == 4 || flags == 6) {
      if (!parse_const_expr(cursor, error, 4096)) return false;
    }
    if (flags <= 3) {
      if (flags == 1 || flags == 2 || flags == 3) {
        std::uint8_t element_kind = 0;
        std::size_t kind_start = cursor.pos;
        if (!cursor.read_u8(element_kind, error)) return false;
        if (element_kind != 0x00) {
          error = ParseError(ErrorKind::InvalidImmediate, cursor.offset(),
                             cursor.base + kind_start,
                             "invalid element kind");
          return false;
        }
      }
      std::uint32_t function_count = 0;
      if (!cursor.read_uleb32(function_count, error)) return false;
      for (std::uint32_t i = 0; i < function_count; ++i) {
        std::size_t index_start = cursor.pos;
        std::uint32_t function_index = 0;
        if (!cursor.read_uleb32(function_index, error)) return false;
        if (function_index >= function_type_by_index.size()) {
          error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                             cursor.base + index_start,
                             "element function index out of range");
          return false;
        }
      }
    } else if (flags <= 7) {
      std::uint8_t element_type = 0;
      if (!cursor.read_value_type(element_type, error)) return false;
      std::uint32_t expression_count = 0;
      if (!cursor.read_uleb32(expression_count, error)) return false;
      for (std::uint32_t i = 0; i < expression_count; ++i) {
        if (!parse_const_expr(cursor, error, 4096)) return false;
      }
    } else {
      error = ParseError(ErrorKind::InvalidImmediate, cursor.offset(),
                         cursor.base + flags_start, "invalid element segment flags");
      return false;
    }
  }
  return true;
}

bool State::parse_code_section(Cursor& cursor, ParseError& error) {
  std::size_t count_offset = cursor.pos;
  std::uint32_t body_count = 0;
  if (!cursor.read_uleb32(body_count, error)) return false;
  code_count_offset = cursor.base + count_offset;
  report.code_count = body_count;
  if (body_count != report.function_count) {
    error = ParseError(ErrorKind::CountMismatch, cursor.offset(),
                       cursor.base + count_offset,
                       "code body count does not match function section count");
    return false;
  }
  for (std::uint32_t body_index = 0; body_index < body_count; ++body_index) {
    std::size_t size_start = cursor.pos;
    std::uint32_t body_size = 0;
    if (!cursor.read_uleb32(body_size, error)) return false;
    if (!cursor.available(body_size)) {
      error = ParseError(ErrorKind::FunctionBodyError, cursor.offset(),
                         cursor.base + size_start,
                         "function body size extends past code section");
      return false;
    }
    Cursor body(cursor.data + cursor.pos, body_size, cursor.base + cursor.pos);
    const std::uint32_t function_index = imported_function_count + body_index;
    if (function_index >= function_type_by_index.size()) {
      error = ParseError(ErrorKind::CountMismatch, cursor.offset(),
                         cursor.base + size_start,
                         "code body has no corresponding function declaration");
      return false;
    }
    if (!parse_function_body(body, function_index, error)) return false;
    cursor.pos += body_size;
  }
  return true;
}

bool State::parse_data_section(Cursor& cursor, ParseError& error) {
  std::uint32_t segment_count = 0;
  if (!cursor.read_uleb32(segment_count, error)) return false;
  report.data_count = segment_count;
  data_section_count = segment_count;
  if (data_count_declared != 0xffffffffu &&
      data_count_declared != segment_count) {
    error = ParseError(ErrorKind::CountMismatch, cursor.offset(), cursor.base,
                       "data section count does not match data count section");
    return false;
  }
  for (std::uint32_t segment = 0; segment < segment_count; ++segment) {
    std::size_t flags_start = cursor.pos;
    std::uint32_t flags = 0;
    if (!cursor.read_uleb32(flags, error)) return false;
    std::uint32_t memory_index = 0;
    if (flags == 0) {
      if (memories.empty()) {
        error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                           cursor.base + flags_start, "data segment references missing memory 0");
        return false;
      }
      if (!parse_const_expr(cursor, error, 4096)) return false;
    } else if (flags == 1) {
      // Passive segment: no offset expression.
    } else if (flags == 2) {
      std::size_t index_start = cursor.pos;
      if (!cursor.read_uleb32(memory_index, error)) return false;
      if (memory_index >= memories.size()) {
        error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                           cursor.base + index_start, "data memory index out of range");
        return false;
      }
      if (!parse_const_expr(cursor, error, 4096)) return false;
    } else {
      error = ParseError(ErrorKind::InvalidImmediate, cursor.offset(),
                         cursor.base + flags_start, "invalid data segment flags");
      return false;
    }
    std::uint32_t byte_length = 0;
    std::size_t length_start = cursor.pos;
    if (!cursor.read_uleb32(byte_length, error)) return false;
    if (!cursor.available(byte_length)) {
      error = ParseError(ErrorKind::SectionTruncated, cursor.base + cursor.length,
                         cursor.base + length_start,
                         "data payload length extends past section");
      return false;
    }
    cursor.pos += byte_length;
  }
  return true;
}

bool State::parse_data_count_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  data_count_declared = count;
  report.data_count_declared = count;
  return true;
}

bool State::parse_tag_section(Cursor& cursor, ParseError& error) {
  std::uint32_t count = 0;
  if (!cursor.read_uleb32(count, error)) return false;
  tag_count += count;
  for (std::uint32_t index = 0; index < count; ++index) {
    std::uint8_t attribute = 0;
    std::uint32_t type_index = 0;
    if (!cursor.read_u8(attribute, error)) return false;
    if (!cursor.read_uleb32(type_index, error)) return false;
    if (type_index >= types.size()) {
      error = ParseError(ErrorKind::IndexOutOfRange, cursor.offset(),
                         cursor.base + cursor.pos, "tag type index out of range");
      return false;
    }
  }
  return true;
}

bool State::finalize() {
  if (failed) return false;
  if (report.function_count != report.code_count) {
    fail(ParseError(ErrorKind::CountMismatch, delivered, delivered,
                    "function section count does not match code section count"));
    return false;
  }
  if (data_count_declared != 0xffffffffu &&
      data_count_declared != data_section_count) {
    fail(ParseError(ErrorKind::CountMismatch, data_count_section_offset,
                    data_count_section_offset,
                    "data count section does not match data section"));
    return false;
  }
  for (const PendingDataReference& reference : pending_data_references) {
    if (reference.index >= data_section_count) {
      fail(ParseError(ErrorKind::IndexOutOfRange, reference.offset,
                     reference.offset, "code data index out of range"));
      return false;
    }
  }
  report.ok = true;
  report.error = ErrorKind::None;
  report.error_code = "OK";
  report.message.clear();
  report.offset = 0;
  report.token_offset = 0;
  report.parser_bytes = estimated_bytes();
  return true;
}

}  // namespace wasmflow::detail
