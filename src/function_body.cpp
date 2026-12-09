#include "validator_internal.hpp"

#include <array>
#include <cstdio>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace wasmflow::detail {

namespace {

enum FrameKind : std::uint8_t {
  kFunctionFrame = 0,
  kBlockFrame = 1,
  kLoopFrame = 2,
  kIfFrame = 3,
  kTryFrame = 4
};

struct ControlFrame {
  std::uint8_t kind = kBlockFrame;
  bool else_seen = false;
};

class FunctionBodyChecker {
 public:
  FunctionBodyChecker(State& state, const Cursor& body,
                      std::uint32_t function_index)
      : state_(state),
        cursor_(body.data, body.length, body.base),
        function_index_(function_index),
        function_type_(&state.types[state.function_type_by_index[function_index]]) {}

  bool run(ParseError& error) {
    if (!read_locals(error)) return false;
    frames_.push_back(ControlFrame{kFunctionFrame});

    while (!cursor_.eof()) {
      const std::size_t opcode_start = cursor_.pos;
      const std::uint8_t opcode = cursor_.read_u8(error);
      if (error.kind != ErrorKind::None) return false;
      ++state_.report.instruction_count;
      if (!dispatch(opcode, opcode_start, error)) return false;
      if (finished_) return true;
    }

    error = ParseError(ErrorKind::FunctionBodyError,
                       cursor_.base + cursor_.length,
                       cursor_.base + cursor_.pos,
                       "function body must end with END opcode");
    return false;
  }

 private:
  State& state_;
  Cursor cursor_;
  std::uint32_t function_index_;
  const FunctionType* function_type_;
  std::vector<LocalGroup> locals_;
  std::uint64_t declared_local_count_ = 0;
  std::vector<ControlFrame> frames_;
  bool finished_ = false;

  bool fail(ParseError& error, ErrorKind kind, std::size_t token_start,
            const std::string& message) {
    error = ParseError(kind, cursor_.offset(), cursor_.base + token_start,
                       message);
    return false;
  }

  bool read_locals(ParseError& error) {
    std::uint32_t group_count = 0;
    if (!cursor_.read_uleb32(group_count, error)) return false;
    for (std::uint32_t group = 0; group < group_count; ++group) {
      LocalGroup local_group;
      std::size_t type_start = cursor_.pos;
      if (!cursor_.read_uleb32(local_group.count, error)) return false;
      if (!cursor_.read_value_type(local_group.type, error)) return false;
      declared_local_count_ += local_group.count;
      if (declared_local_count_ > 0xffffffffULL) {
        return fail(error, ErrorKind::TooManyLocals, type_start,
                    "too many declared locals");
      }
      locals_.push_back(local_group);
    }
    return true;
  }

  std::uint64_t local_count() const {
    return static_cast<std::uint64_t>(function_type_->params.size()) +
           declared_local_count_;
  }

  bool check_local_index(std::uint32_t index, std::size_t start,
                         ParseError& error) {
    if (static_cast<std::uint64_t>(index) >= local_count()) {
      return fail(error, ErrorKind::IndexOutOfRange, start,
                  "local index is out of range");
    }
    return true;
  }

  bool check_function_index(std::uint32_t index, std::size_t start,
                            ParseError& error) {
    if (index >= state_.function_type_by_index.size()) {
      return fail(error, ErrorKind::IndexOutOfRange, start,
                  "function index is out of range");
    }
    return true;
  }

  bool check_type_index(std::uint32_t index, std::size_t start,
                        ParseError& error) {
    if (index >= state_.types.size()) {
      return fail(error, ErrorKind::IndexOutOfRange, start,
                  "type index is out of range");
    }
    return true;
  }

  bool check_table_index(std::uint32_t index, std::size_t start,
                         ParseError& error) {
    if (index >= state_.tables.size()) {
      return fail(error, ErrorKind::IndexOutOfRange, start,
                  "table index is out of range");
    }
    return true;
  }

  bool check_memory_index(std::uint32_t index, std::size_t start,
                          ParseError& error) {
    if (index >= state_.memories.size()) {
      return fail(error, ErrorKind::IndexOutOfRange, start,
                  "memory index is out of range");
    }
    return true;
  }

  bool check_global_index(std::uint32_t index, std::size_t start,
                          ParseError& error) {
    if (index >= state_.globals.size()) {
      return fail(error, ErrorKind::IndexOutOfRange, start,
                  "global index is out of range");
    }
    return true;
  }

  bool check_label_depth(std::uint32_t depth, std::size_t start,
                         ParseError& error) {
    const std::size_t control_count = frames_.size() - 1;
    if (depth >= control_count) {
      return fail(error, ErrorKind::ControlStackError, start,
                  "branch label depth is out of range");
    }
    return true;
  }

  bool read_block_type(std::size_t start, ParseError& error) {
    std::uint8_t first = 0;
    std::size_t first_start = cursor_.pos;
    if (!cursor_.read_u8(first, error)) return false;
    if (first == 0x40 || is_value_type(first)) return true;
    cursor_.pos = first_start;
    std::uint32_t type_index = 0;
    if (!cursor_.read_uleb32(type_index, error)) return false;
    return check_type_index(type_index, start, error);
  }

  bool read_mem_location(unsigned natural_alignment_log2, std::size_t start,
                         ParseError& error) {
    std::uint32_t alignment = 0;
    if (!cursor_.read_uleb32(alignment, error)) return false;
    const bool has_memory_index = (alignment & 0x40u) != 0;
    alignment &= 0x3fu;
    if (alignment >= 32 || alignment > natural_alignment_log2) {
      return fail(error, ErrorKind::InvalidImmediate, start,
                  "invalid memory alignment");
    }
    if (has_memory_index) {
      std::uint32_t memory_index = 0;
      std::size_t index_start = cursor_.pos;
      if (!cursor_.read_uleb32(memory_index, error)) return false;
      if (!check_memory_index(memory_index, index_start, error)) return false;
    }
    std::uint64_t offset = 0;
    if (!cursor_.read_uleb64(offset, error)) return false;
    (void)offset;
    return true;
  }

  bool read_call_indirect(std::size_t /*start*/, ParseError& error) {
    std::uint32_t type_index = 0;
    std::size_t type_start = cursor_.pos;
    if (!cursor_.read_uleb32(type_index, error)) return false;
    if (!check_type_index(type_index, type_start, error)) return false;
    std::uint32_t table_index = 0;
    std::size_t table_start = cursor_.pos;
    if (!cursor_.read_uleb32(table_index, error)) return false;
    return check_table_index(table_index, table_start, error);
  }

  bool handle_else(std::size_t start, ParseError& error) {
    if (frames_.size() < 2 || frames_.back().kind != kIfFrame) {
      return fail(error, ErrorKind::ControlStackError, start,
                  "ELSE without a matching IF");
    }
    if (frames_.back().else_seen) {
      return fail(error, ErrorKind::ControlStackError, start,
                  "duplicate ELSE in IF block");
    }
    frames_.back().else_seen = true;
    return true;
  }

  bool handle_end(std::size_t start, ParseError& error) {
    if (frames_.size() == 1 && frames_.front().kind == kFunctionFrame) {
      if (cursor_.pos != cursor_.length) {
        return fail(error, ErrorKind::TrailingBytes, start,
                    "bytes remain after function END");
      }
      finished_ = true;
      return true;
    }
    if (frames_.size() <= 1) {
      return fail(error, ErrorKind::ControlStackError, start,
                  "END without a matching block");
    }
    frames_.pop_back();
    return true;
  }

  bool dispatch_prefix_fc(std::size_t prefix_start, ParseError& error) {
    (void)prefix_start;
    std::uint32_t subop = 0;
    std::size_t sub_start = cursor_.pos;
    if (!cursor_.read_uleb32(subop, error)) return false;
    switch (subop) {
      case 0x00: case 0x01: case 0x02: case 0x03:
      case 0x04: case 0x05: case 0x06: case 0x07:
      case 0x13: case 0x14: case 0x15: case 0x16:
        return true;
      case 0x08: {
        std::uint32_t data_index = 0;
        std::size_t data_start = cursor_.pos;
        if (!cursor_.read_uleb32(data_index, error)) return false;
        if (state_.data_count_declared != 0xffffffffu) {
          if (data_index >= state_.data_count_declared) {
            return fail(error, ErrorKind::IndexOutOfRange, data_start,
                        "data index out of range");
          }
        } else {
          state_.pending_data_references.push_back(
              PendingDataReference{cursor_.offset(), data_index});
        }
        std::uint32_t memory_index = 0;
        std::size_t memory_start = cursor_.pos;
        if (!cursor_.read_uleb32(memory_index, error)) return false;
        return check_memory_index(memory_index, memory_start, error);
      }
      case 0x09: {
        std::uint32_t data_index = 0;
        std::size_t start = cursor_.pos;
        if (!cursor_.read_uleb32(data_index, error)) return false;
        if (state_.data_count_declared != 0xffffffffu) {
          if (data_index >= state_.data_count_declared) {
            return fail(error, ErrorKind::IndexOutOfRange, start,
                        "data index out of range");
          }
        } else {
          state_.pending_data_references.push_back(
              PendingDataReference{cursor_.offset(), data_index});
        }
        return true;
      }
      case 0x0a: {
        std::uint32_t destination = 0;
        std::uint32_t source = 0;
        std::size_t dest_start = cursor_.pos;
        if (!cursor_.read_uleb32(destination, error)) return false;
        if (!check_memory_index(destination, dest_start, error)) return false;
        std::size_t source_start = cursor_.pos;
        if (!cursor_.read_uleb32(source, error)) return false;
        return check_memory_index(source, source_start, error);
      }
      case 0x0b: {
        std::uint32_t memory_index = 0;
        std::size_t start = cursor_.pos;
        if (!cursor_.read_uleb32(memory_index, error)) return false;
        return check_memory_index(memory_index, start, error);
      }
      case 0x0c: {
        std::uint32_t element_index = 0;
        std::uint32_t table_index = 0;
        std::size_t element_start = cursor_.pos;
        if (!cursor_.read_uleb32(element_index, error)) return false;
        if (element_index >= state_.element_section_count) {
          return fail(error, ErrorKind::IndexOutOfRange, element_start,
                      "element segment index out of range");
        }
        std::size_t table_start = cursor_.pos;
        if (!cursor_.read_uleb32(table_index, error)) return false;
        return check_table_index(table_index, table_start, error);
      }
      case 0x0d: {
        std::uint32_t element_index = 0;
        std::size_t start = cursor_.pos;
        if (!cursor_.read_uleb32(element_index, error)) return false;
        if (element_index >= state_.element_section_count) {
          return fail(error, ErrorKind::IndexOutOfRange, start,
                      "element segment index out of range");
        }
        return true;
      }
      case 0x0e: {
        std::uint32_t destination = 0;
        std::uint32_t source = 0;
        std::size_t dest_start = cursor_.pos;
        if (!cursor_.read_uleb32(destination, error)) return false;
        if (!check_table_index(destination, dest_start, error)) return false;
        std::size_t source_start = cursor_.pos;
        if (!cursor_.read_uleb32(source, error)) return false;
        return check_table_index(source, source_start, error);
      }
      case 0x0f: case 0x10: case 0x11: {
        std::uint32_t table_index = 0;
        std::size_t start = cursor_.pos;
        if (!cursor_.read_uleb32(table_index, error)) return false;
        return check_table_index(table_index, start, error);
      }
      default:
        return fail(error, ErrorKind::InvalidOpcode, sub_start,
                    "unknown FC-prefixed opcode");
    }
  }

  bool dispatch_prefix_fd(std::size_t prefix_start, ParseError& error) {
    std::uint32_t subop = 0;
    std::size_t sub_start = cursor_.pos;
    if (!cursor_.read_uleb32(subop, error)) return false;

    if (subop <= 0x0b) return read_mem_location(4, prefix_start, error);
    if (subop == 0x0c) {
      if (!cursor_.need(16, error)) return false;
      cursor_.pos += 16;
      return true;
    }
    if (subop == 0x0d) {
      if (!cursor_.need(16, error)) return false;
      for (std::size_t i = 0; i < 16; ++i) {
        if (cursor_.data[cursor_.pos + i] > 31) {
          return fail(error, ErrorKind::InvalidImmediate, prefix_start,
                     "invalid shuffle lane index");
        }
      }
      cursor_.pos += 16;
      return true;
    }
    if (subop >= 0x15 && subop <= 0x22) {
      const unsigned max_lane =
          (subop <= 0x17) ? 15 : (subop <= 0x1a) ? 7 :
          (subop <= 0x1c) ? 3 : (subop <= 0x1e) ? 1 :
          (subop <= 0x20) ? 3 : 1;
      std::uint8_t lane = cursor_.read_u8(error);
      if (error.kind != ErrorKind::None) return false;
      if (lane > max_lane) {
        return fail(error, ErrorKind::InvalidImmediate,
                    cursor_.pos - 1, "SIMD lane index out of range");
      }
      return true;
    }
    if (subop >= 0x54 && subop <= 0x5b) {
      const unsigned natural = (subop <= 0x55 || subop == 0x58 || subop == 0x59) ? 1
                              : (subop <= 0x57 || subop == 0x5a || subop == 0x5b) ? 3
                              : 2;
      if (!read_mem_location(natural, prefix_start, error)) return false;
      const unsigned max_lane =
          (subop == 0x54 || subop == 0x58) ? 15 :
          (subop == 0x55 || subop == 0x59) ? 7 :
          (subop == 0x56 || subop == 0x5a) ? 3 : 1;
      std::uint8_t lane = cursor_.read_u8(error);
      if (error.kind != ErrorKind::None) return false;
      if (lane > max_lane) {
        return fail(error, ErrorKind::InvalidImmediate,
                    cursor_.pos - 1, "SIMD load/store lane index out of range");
      }
      return true;
    }
    if (subop == 0x5c || subop == 0x5d) {
      return read_mem_location(subop == 0x5c ? 2 : 3, prefix_start, error);
    }
    if (subop <= 0x113) return true;
    return fail(error, ErrorKind::InvalidOpcode, sub_start,
                "unknown FD-prefixed SIMD opcode");
  }

  bool dispatch_prefix_fe(std::size_t prefix_start, ParseError& error) {
    std::uint32_t subop = 0;
    std::size_t sub_start = cursor_.pos;
    if (!cursor_.read_uleb32(subop, error)) return false;
    if (subop == 0x03) {
      std::uint8_t consistency = cursor_.read_u8(error);
      if (error.kind != ErrorKind::None) return false;
      if (consistency != 0) {
        return fail(error, ErrorKind::InvalidImmediate, cursor_.pos - 1,
                    "atomic fence consistency byte must be zero");
      }
      return true;
    }
    if (subop == 0x00) return read_mem_location(2, prefix_start, error);
    if (subop == 0x01 || subop == 0x02) {
      return read_mem_location(subop == 0x01 ? 2 : 3, prefix_start, error);
    }
    if (subop >= 0x10 && subop <= 0x4e) {
      unsigned natural = 2;
      if (subop == 0x11 || subop == 0x16 || subop == 0x18 ||
          subop == 0x1d || subop == 0x1f || subop == 0x24 ||
          subop == 0x26 || subop == 0x2b || subop == 0x2d ||
          subop == 0x32 || subop == 0x34 || subop == 0x39 ||
          subop == 0x3b || subop == 0x40 || subop == 0x42 ||
          subop == 0x47 || subop == 0x49 || subop == 0x4e) {
        natural = 3;
      } else if (subop >= 0x12 && (subop == 0x12 || subop == 0x14 ||
                                  subop == 0x19 || subop == 0x1a ||
                                  subop == 0x1b || subop == 0x1c ||
                                  subop == 0x20 || subop == 0x21 ||
                                  subop == 0x22 || subop == 0x23 ||
                                  subop == 0x27 || subop == 0x28 ||
                                  subop == 0x29 || subop == 0x2a ||
                                  subop == 0x2e || subop == 0x2f ||
                                  subop == 0x30 || subop == 0x31 ||
                                  subop == 0x35 || subop == 0x36 ||
                                  subop == 0x37 || subop == 0x38 ||
                                  subop == 0x3c || subop == 0x3d ||
                                  subop == 0x3e || subop == 0x3f ||
                                  subop == 0x43 || subop == 0x44 ||
                                  subop == 0x45 || subop == 0x46 ||
                                  subop == 0x4a || subop == 0x4b ||
                                  subop == 0x4c || subop == 0x4d)) {
        natural = 0;
      }
      return read_mem_location(natural, prefix_start, error);
    }
    return fail(error, ErrorKind::InvalidOpcode, sub_start,
                "unknown FE-prefixed atomic opcode");
  }

  bool dispatch_prefix_fb(std::size_t prefix_start, ParseError& error) {
    (void)prefix_start;
    std::uint32_t subop = 0;
    std::size_t sub_start = cursor_.pos;
    if (!cursor_.read_uleb32(subop, error)) return false;
    return fail(error, ErrorKind::UnsupportedFeature, sub_start,
                "GC-prefixed function opcodes are outside this validator's "
                "MVP/reference-types subset");
  }

  bool dispatch(std::uint8_t opcode, std::size_t start, ParseError& error) {
    switch (opcode) {
      case 0x00: return true;
      case 0x01: return true;
      case 0x02:
        if (!read_block_type(start, error)) return false;
        frames_.push_back(ControlFrame{kBlockFrame});
        return true;
      case 0x03:
        if (!read_block_type(start, error)) return false;
        frames_.push_back(ControlFrame{kLoopFrame});
        return true;
      case 0x04:
        if (!read_block_type(start, error)) return false;
        frames_.push_back(ControlFrame{kIfFrame});
        return true;
      case 0x05: return handle_else(start, error);
      case 0x06:
        if (!read_block_type(start, error)) return false;
        frames_.push_back(ControlFrame{kTryFrame});
        return true;
      case 0x07: {
        std::uint32_t tag_index = 0;
        std::size_t tag_start = cursor_.pos;
        if (!cursor_.read_uleb32(tag_index, error)) return false;
        if (tag_index >= state_.tag_count) {
          return fail(error, ErrorKind::IndexOutOfRange, tag_start,
                      "exception tag index out of range");
        }
        if (frames_.empty() || frames_.back().kind != kTryFrame) {
          return fail(error, ErrorKind::ControlStackError, start,
                      "CATCH without a matching TRY");
        }
        return true;
      }
      case 0x08: {
        std::uint32_t tag_index = 0;
        std::size_t tag_start = cursor_.pos;
        if (!cursor_.read_uleb32(tag_index, error)) return false;
        return tag_index < state_.tag_count ||
               fail(error, ErrorKind::IndexOutOfRange, tag_start,
                    "throw tag index out of range");
      }
      case 0x09:
      case 0x18: {
        std::uint32_t depth = 0;
        std::size_t label_start = cursor_.pos;
        if (!cursor_.read_uleb32(depth, error)) return false;
        return check_label_depth(depth, label_start, error);
      }
      case 0x0a: return true;
      case 0x0b: return handle_end(start, error);
      case 0x0c:
      case 0x0d: {
        std::uint32_t depth = 0;
        std::size_t label_start = cursor_.pos;
        if (!cursor_.read_uleb32(depth, error)) return false;
        return check_label_depth(depth, label_start, error);
      }
      case 0x0e: {
        std::uint32_t target_count = 0;
        if (!cursor_.read_uleb32(target_count, error)) return false;
        for (std::uint32_t i = 0; i < target_count; ++i) {
          std::uint32_t depth = 0;
          std::size_t label_start = cursor_.pos;
          if (!cursor_.read_uleb32(depth, error)) return false;
          if (!check_label_depth(depth, label_start, error)) return false;
        }
        std::uint32_t default_depth = 0;
        std::size_t default_start = cursor_.pos;
        if (!cursor_.read_uleb32(default_depth, error)) return false;
        return check_label_depth(default_depth, default_start, error);
      }
      case 0x0f: return true;
      case 0x10: {
        std::uint32_t function_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(function_index, error)) return false;
        return check_function_index(function_index, index_start, error);
      }
      case 0x11: return read_call_indirect(start, error);
      case 0x12: {
        std::uint32_t function_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(function_index, error)) return false;
        return check_function_index(function_index, index_start, error);
      }
      case 0x13: return read_call_indirect(start, error);
      case 0x14:
      case 0x15: {
        std::uint32_t type_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(type_index, error)) return false;
        return check_type_index(type_index, index_start, error);
      }
      case 0x19: return true;
      case 0x1f: {
        if (!read_block_type(start, error)) return false;
        std::uint32_t catch_count = 0;
        if (!cursor_.read_uleb32(catch_count, error)) return false;
        for (std::uint32_t i = 0; i < catch_count; ++i) {
          std::uint8_t handler = cursor_.read_u8(error);
          if (error.kind != ErrorKind::None) return false;
          if (handler >= 4) {
            return fail(error, ErrorKind::InvalidImmediate,
                        cursor_.pos - 1, "invalid try_table catch handler");
          }
          if ((handler & 0x02u) == 0) {
            std::uint32_t tag_index = 0;
            std::size_t tag_start = cursor_.pos;
            if (!cursor_.read_uleb32(tag_index, error)) return false;
            if (tag_index >= state_.tag_count) {
              return fail(error, ErrorKind::IndexOutOfRange, tag_start,
                          "catch tag index out of range");
            }
          }
          std::uint32_t depth = 0;
          std::size_t label_start = cursor_.pos;
          if (!cursor_.read_uleb32(depth, error)) return false;
          if (!check_label_depth(depth, label_start, error)) return false;
        }
        frames_.push_back(ControlFrame{kTryFrame});
        return true;
      }
      case 0x1a: return true;
      case 0x1b: return true;
      case 0x1c: {
        std::uint32_t type_count = 0;
        if (!cursor_.read_uleb32(type_count, error)) return false;
        if (type_count == 0) {
          return fail(error, ErrorKind::InvalidImmediate, start,
                      "select type vector must not be empty");
        }
        for (std::uint32_t i = 0; i < type_count; ++i) {
          std::uint8_t type = 0;
          if (!cursor_.read_value_type(type, error)) return false;
        }
        return true;
      }
      case 0x20: case 0x21: case 0x22: {
        std::uint32_t local_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(local_index, error)) return false;
        return check_local_index(local_index, index_start, error);
      }
      case 0x23: case 0x24: {
        std::uint32_t global_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(global_index, error)) return false;
        return check_global_index(global_index, index_start, error);
      }
      case 0x25: case 0x26: {
        std::uint32_t table_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(table_index, error)) return false;
        return check_table_index(table_index, index_start, error);
      }
      case 0x28: return read_mem_location(2, start, error);
      case 0x29: return read_mem_location(3, start, error);
      case 0x2a: return read_mem_location(2, start, error);
      case 0x2b: return read_mem_location(3, start, error);
      case 0x2c: case 0x2d: case 0x3a: return read_mem_location(0, start, error);
      case 0x2e: case 0x2f: case 0x3b: return read_mem_location(1, start, error);
      case 0x30: case 0x31: case 0x3c: return read_mem_location(0, start, error);
      case 0x32: case 0x33: case 0x3d: return read_mem_location(1, start, error);
      case 0x34: case 0x35: case 0x3e: return read_mem_location(2, start, error);
      case 0x36: return read_mem_location(2, start, error);
      case 0x37: case 0x39: return read_mem_location(3, start, error);
      case 0x38: return read_mem_location(2, start, error);
      case 0x3f: case 0x40: {
        std::uint32_t memory_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(memory_index, error)) return false;
        return check_memory_index(memory_index, index_start, error);
      }
      case 0x41: {
        std::int32_t value = 0;
        return cursor_.read_sleb32(value, error);
      }
      case 0x42: {
        std::int64_t value = 0;
        return cursor_.read_sleb64(value, error);
      }
      case 0x43:
        if (!cursor_.need(4, error)) return false;
        cursor_.pos += 4;
        return true;
      case 0x44:
        if (!cursor_.need(8, error)) return false;
        cursor_.pos += 8;
        return true;
      case 0xc0: case 0xc1: case 0xc2: case 0xc3: case 0xc4:
        return true;
      case 0xd0: {
        std::int64_t heap_type = 0;
        std::size_t type_start = cursor_.pos;
        if (!cursor_.read_sleb64(heap_type, error)) return false;
        if (heap_type < 0) {
          const std::uint8_t type_code =
              static_cast<std::uint8_t>(static_cast<std::int8_t>(heap_type));
          if (!is_value_type(type_code)) {
            return fail(error, ErrorKind::InvalidType, type_start,
                        "invalid reference heap type");
          }
        } else if (static_cast<std::uint64_t>(heap_type) >= state_.types.size()) {
          return fail(error, ErrorKind::IndexOutOfRange, type_start,
                      "reference type index out of range");
        }
        return true;
      }
      case 0xd1: return true;
      case 0xd2: {
        std::uint32_t function_index = 0;
        std::size_t index_start = cursor_.pos;
        if (!cursor_.read_uleb32(function_index, error)) return false;
        return check_function_index(function_index, index_start, error);
      }
      case 0xd4: return true;
      case 0xd5: case 0xd6: {
        std::uint32_t depth = 0;
        std::size_t label_start = cursor_.pos;
        if (!cursor_.read_uleb32(depth, error)) return false;
        return check_label_depth(depth, label_start, error);
      }
      case 0xfc: return dispatch_prefix_fc(start, error);
      case 0xfd: return dispatch_prefix_fd(start, error);
      case 0xfe: return dispatch_prefix_fe(start, error);
      case 0xfb: return dispatch_prefix_fb(start, error);
      default:
        break;
    }
    if (opcode >= 0x45 && opcode <= 0xc4) return true;
    return fail(error, ErrorKind::InvalidOpcode, start,
                "unknown WebAssembly opcode 0x" +
                    [](std::uint8_t value) {
                      char buffer[4];
                      std::snprintf(buffer, sizeof(buffer), "%02x", value);
                      return std::string(buffer);
                    }(opcode));
  }
};

}  // namespace

bool State::parse_function_body(const Cursor& body,
                                std::uint32_t function_index,
                                ParseError& error) {
  FunctionBodyChecker checker(*this, body, function_index);
  return checker.run(error);
}

}  // namespace wasmflow::detail
