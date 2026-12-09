#include "turtle_stream/turtle.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <optional>
#include <sstream>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace turtle_stream {
namespace {

const std::string RDF_NS =
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#";
const std::string XSD_NS =
    "http://www.w3.org/2001/XMLSchema#";
const std::string RDF_TYPE = RDF_NS + "type";
const std::string RDF_FIRST = RDF_NS + "first";
const std::string RDF_REST = RDF_NS + "rest";
const std::string RDF_NIL = RDF_NS + "nil";
const std::string XSD_INTEGER = XSD_NS + "integer";
const std::string XSD_DECIMAL = XSD_NS + "decimal";
const std::string XSD_DOUBLE = XSD_NS + "double";
const std::string XSD_BOOLEAN = XSD_NS + "boolean";

bool is_ascii_alpha(char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}

bool is_ascii_digit(char c) { return c >= '0' && c <= '9'; }

bool is_hex_digit(char c) {
    return is_ascii_digit(c) || (c >= 'a' && c <= 'f') ||
           (c >= 'A' && c <= 'F');
}

int hex_value(char c) {
    if (is_ascii_digit(c)) return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return c - 'A' + 10;
}

bool is_turtle_space(char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r';
}

bool is_name_start(unsigned char c) {
    return is_ascii_alpha(static_cast<char>(c)) || c >= 0x80 || c == '_';
}

bool is_pn_chars_byte(unsigned char c) {
    return is_ascii_alpha(static_cast<char>(c)) || is_ascii_digit(static_cast<char>(c)) ||
           c >= 0x80 || c == '_';
}

bool pn_dot_can_continue(char c) {
    unsigned char uc = static_cast<unsigned char>(c);
    return is_pn_chars_byte(uc) || c == '-' || c == '.' || c == ':' ||
           c == '%' || c == '\\';
}

bool is_pn_local_escape(char c) {
    static constexpr std::string_view escapes =
        "_~.-!$&'()*+,;=/?#@%";
    return escapes.find(c) != std::string_view::npos;
}

void append_utf8(std::string& out, std::uint32_t codepoint) {
    if (codepoint <= 0x7F) {
        out.push_back(static_cast<char>(codepoint));
    } else if (codepoint <= 0x7FF) {
        out.push_back(static_cast<char>(0xC0 | (codepoint >> 6)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
    } else if (codepoint <= 0xFFFF) {
        out.push_back(static_cast<char>(0xE0 | (codepoint >> 12)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
    } else if (codepoint <= 0x10FFFF) {
        out.push_back(static_cast<char>(0xF0 | (codepoint >> 18)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
    } else {
        throw std::runtime_error("Unicode escape is out of range");
    }
}

std::string remove_dot_segments(std::string input) {
    std::string output;
    while (!input.empty()) {
        if (input.compare(0, 3, "../") == 0) {
            input.erase(0, 3);
        } else if (input.compare(0, 2, "./") == 0) {
            input.erase(0, 2);
        } else if (input.compare(0, 3, "/./") == 0) {
            input.replace(0, 3, "/");
        } else if (input == "/.") {
            input = "/";
        } else if (input.compare(0, 4, "/../") == 0) {
            std::size_t slash = output.rfind('/');
            if (slash == std::string::npos) output.clear();
            else output.erase(slash);
            input.replace(0, 4, "/");
        } else if (input == "/..") {
            std::size_t slash = output.rfind('/');
            if (slash == std::string::npos) output.clear();
            else output.erase(slash);
            input = "/";
        } else if (input == "." || input == "..") {
            input.clear();
        } else {
            std::size_t next = input.find('/', 1);
            if (next == std::string::npos) {
                output += input;
                input.clear();
            } else {
                output.append(input, 0, next);
                input.erase(0, next);
            }
        }
    }
    return output;
}

struct UriParts {
    std::string scheme;
    bool has_authority = false;
    std::string authority;
    std::string path;
    bool has_query = false;
    std::string query;
    bool has_fragment = false;
    std::string fragment;
};

UriParts parse_uri_parts(std::string_view uri) {
    UriParts parts;
    std::size_t colon = uri.find(':');
    if (colon != std::string_view::npos && colon > 0 && is_ascii_alpha(uri[0])) {
        bool valid_scheme = true;
        for (std::size_t i = 1; i < colon; ++i) {
            char c = uri[i];
            if (!(is_ascii_alpha(c) || is_ascii_digit(c) || c == '+' || c == '-' ||
                  c == '.')) {
                valid_scheme = false;
                break;
            }
        }
        if (valid_scheme) {
            parts.scheme = std::string(uri.substr(0, colon));
            uri.remove_prefix(colon + 1);
        }
    }

    std::size_t fragment_pos = uri.find('#');
    if (fragment_pos != std::string_view::npos) {
        parts.has_fragment = true;
        parts.fragment = std::string(uri.substr(fragment_pos + 1));
        uri.remove_suffix(uri.size() - fragment_pos);
    }
    std::size_t query_pos = uri.find('?');
    if (query_pos != std::string_view::npos) {
        parts.has_query = true;
        parts.query = std::string(uri.substr(query_pos + 1));
        uri.remove_suffix(uri.size() - query_pos);
    }
    if (uri.substr(0, 2) == "//") {
        parts.has_authority = true;
        uri.remove_prefix(2);
        std::size_t end = uri.find('/');
        if (end == std::string_view::npos) {
            parts.authority = std::string(uri);
            parts.path.clear();
        } else {
            parts.authority = std::string(uri.substr(0, end));
            parts.path = std::string(uri.substr(end));
        }
    } else {
        parts.path = std::string(uri);
    }
    return parts;
}

std::string serialize_uri(const UriParts& parts) {
    std::string result;
    if (!parts.scheme.empty()) {
        result += parts.scheme;
        result.push_back(':');
    }
    if (parts.has_authority) {
        result += "//";
        result += parts.authority;
    }
    result += parts.path;
    if (parts.has_query) {
        result.push_back('?');
        result += parts.query;
    }
    if (parts.has_fragment) {
        result.push_back('#');
        result += parts.fragment;
    }
    return result;
}

void append_nt_escaped(std::string& result, std::string_view value) {
    for (unsigned char c : value) {
        switch (c) {
            case '\b': result += "\\b"; break;
            case '\t': result += "\\t"; break;
            case '\n': result += "\\n"; break;
            case '\f': result += "\\f"; break;
            case '\r': result += "\\r"; break;
            case '"': result += "\\\""; break;
            case '\\': result += "\\\\"; break;
            default:
                if (c < 0x20) {
                    static constexpr char hex[] = "0123456789ABCDEF";
                    result += "\\u00";
                    result.push_back(hex[(c >> 4) & 0xF]);
                    result.push_back(hex[c & 0xF]);
                } else {
                    result.push_back(static_cast<char>(c));
                }
                break;
        }
    }
}

// Incremental lexical framer.  It understands the quoting and token rules that
// can hide a '.' inside a Turtle token, so chunk boundaries do not change where
// a complete statement ends.
class StatementFramer {
public:
    enum class Mode { Normal, Comment, Iri, String, TripleString, QuoteLead };

    std::size_t scanned = 0;
    std::size_t depth = 0;
    Mode mode = Mode::Normal;
    char quote = 0;
    int quote_run = 0;
    bool escape = false;
    int token_kind = 0;  // 0 none, 1 name/QName, 2 numeric
    std::size_t deferred_dot = std::numeric_limits<std::size_t>::max();
    int deferred_token_kind = 0;

    void reset() { *this = StatementFramer{}; }

    std::optional<std::size_t> scan(const std::string& buffer, std::size_t end) {
        if (deferred_dot != std::numeric_limits<std::size_t>::max()) {
            if (scanned >= end) return std::nullopt;
            char next = buffer[scanned];
            std::size_t dot = deferred_dot;
            int kind = deferred_token_kind;
            deferred_dot = std::numeric_limits<std::size_t>::max();
            deferred_token_kind = 0;
            bool continues = false;
            if (kind == 2) {
                continues = is_ascii_digit(next) || next == 'e' || next == 'E';
            } else if (kind == 1) {
                continues = pn_dot_can_continue(next);
            } else {
                continues = is_ascii_digit(next);  // Leading ".1".
            }
            if (!continues) return dot;
            // The deferred dot was part of a name token; process the new byte.
        }

        while (scanned < end) {
            std::size_t index = scanned++;
            char c = buffer[index];

            switch (mode) {
                case Mode::Normal: {
                    auto dot = normal_byte(buffer, c, index, end);
                    if (dot) return dot;
                    break;
                }
                case Mode::Comment:
                    if (c == '\n' || c == '\r') mode = Mode::Normal;
                    break;
                case Mode::Iri:
                    if (escape) {
                        escape = false;
                    } else if (c == '\\') {
                        escape = true;
                    } else if (c == '>') {
                        mode = Mode::Normal;
                        token_kind = 0;
                    }
                    break;
                case Mode::String:
                    if (escape) {
                        escape = false;
                    } else if (c == '\\') {
                        escape = true;
                    } else if (c == quote) {
                        mode = Mode::Normal;
                        token_kind = 0;
                    }
                    break;
                case Mode::TripleString:
                    if (escape) {
                        escape = false;
                    } else if (c == '\\') {
                        escape = true;
                    } else if (c == quote) {
                        ++quote_run;
                        if (quote_run >= 3) {
                            mode = Mode::Normal;
                            quote_run = 0;
                            token_kind = 0;
                        }
                    } else {
                        quote_run = 0;
                    }
                    break;
                case Mode::QuoteLead:
                    if (c == quote) {
                        ++quote_run;
                        if (quote_run >= 3) {
                            mode = Mode::TripleString;
                            quote_run = 0;
                        }
                    } else if (quote_run == 1) {
                        mode = Mode::String;
                        escape = false;
                        handle_string_content(c);
                    } else {
                        mode = Mode::Normal;
                        auto dot = normal_byte(buffer, c, index, end);
                        if (dot) return dot;
                    }
                    break;
            }
        }
        return std::nullopt;
    }

private:
    void handle_string_content(char c) {
        if (escape) {
            escape = false;
        } else if (c == '\\') {
            escape = true;
        } else if (c == quote) {
            mode = Mode::Normal;
        }
    }

    std::optional<std::size_t> normal_byte(const std::string& buffer, char c,
                                          std::size_t index, std::size_t end) {
        unsigned char uc = static_cast<unsigned char>(c);
        if (is_turtle_space(c)) {
            token_kind = 0;
            return std::nullopt;
        }
        if (c == '#') {
            mode = Mode::Comment;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == '<') {
            mode = Mode::Iri;
            escape = false;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == '"' || c == '\'') {
            mode = Mode::QuoteLead;
            quote = c;
            quote_run = 1;
            escape = false;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == '[') {
            ++depth;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == '(') {
            ++depth;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == ']') {
            if (depth > 0) --depth;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == ')') {
            if (depth > 0) --depth;
            token_kind = 0;
            return std::nullopt;
        }
        if (c == ';' || c == ',') {
            token_kind = 0;
            return std::nullopt;
        }
        if (c == '.' && depth == 0) {
            bool has_next = index + 1 < end;
            if (!has_next) {
                deferred_dot = index;
                deferred_token_kind = token_kind;
                return std::nullopt;
            }
            if (token_kind == 2) {
                char next_char = has_next ? buffer[index + 1] : '\0';
                if (has_next && (is_ascii_digit(next_char) || next_char == 'e' ||
                                 next_char == 'E')) {
                    return std::nullopt;
                }
                return index;
            }
            if (has_next && pn_dot_can_continue(buffer[index + 1])) return std::nullopt;
            return index;
        }
        if (is_ascii_digit(c) || c == '+' || c == '-') {
            if (token_kind == 0) token_kind = 2;
        } else if (is_name_start(uc) || c == ':') {
            if (token_kind == 0) token_kind = 1;
        }
        return std::nullopt;
    }
};

struct ParseContext {
    Options options;
    TripleSink sink;
    std::unordered_map<std::string, std::string> prefixes;
    std::string base_iri;
    std::uint64_t next_blank_serial = 1;
    std::unordered_map<std::string, std::uint64_t> explicit_blank_serials;
    std::uint64_t triple_count = 0;
    std::size_t base_offset = 0;
    std::size_t base_line = 0;
    std::size_t base_column = 0;

    Term make_iri(std::string iri, std::size_t offset) {
        Term term;
        term.kind = TermKind::Iri;
        term.value = std::move(iri);
        term.offset = offset;
        return term;
    }

    Term make_anonymous(std::size_t offset) {
        Term term;
        term.kind = TermKind::Blank;
        term.offset = offset;
        term.blank.explicit_label = false;
        term.blank.serial = next_blank_serial++;
        term.blank.label = "anon-" + std::to_string(term.blank.serial);
        return term;
    }

    Term make_explicit_blank(std::string label, std::size_t offset) {
        Term term;
        term.kind = TermKind::Blank;
        term.offset = offset;
        term.blank.explicit_label = true;
        auto it = explicit_blank_serials.find(label);
        if (it == explicit_blank_serials.end()) {
            std::uint64_t serial = next_blank_serial++;
            explicit_blank_serials.emplace(label, serial);
            term.blank.serial = serial;
        } else {
            term.blank.serial = it->second;
        }
        term.blank.label = std::move(label);
        return term;
    }

    void emit(const Triple& triple) {
        ++triple_count;
        if (sink) sink(triple);
    }
};

class UnitParser {
public:
    UnitParser(const std::string& source, ParseContext& context)
        : source_(source), context_(context) {}

    void parse_unit() {
        skip_trivia();
        if (eof()) return;
        while (true) {
            skip_trivia();
            if (eof()) fail("expected '.' at end of statement", source_.size());
            int kind = parse_body_kind();
            skip_trivia();
            if (kind == 2) {
                if (eof()) return;
                if (!eof() && peek() == '.') {
                    fail("SPARQL-style PREFIX/BASE directive must not use a terminating '.'",
                         position_);
                }
                continue;
            }
            if (!eof() && peek() == '.') {
                ++position_;
                skip_trivia();
                if (!eof()) fail("unexpected bytes after statement terminator", position_);
                return;
            }
            fail("expected '.' at end of statement", position_);
        }
    }

private:
    const std::string& source_;
    ParseContext& context_;
    std::size_t position_ = 0;

    bool eof() const { return position_ >= source_.size(); }
    char peek(std::size_t offset = 0) const {
        return position_ + offset < source_.size() ? source_[position_ + offset] : '\0';
    }
    char get_char() {
        if (eof()) fail("unexpected end of input", source_.size());
        return source_[position_++];
    }
    std::size_t absolute_position(std::size_t relative) const {
        return context_.base_offset + relative;
    }

    [[noreturn]] void fail(const std::string& message, std::size_t relative) {
        std::size_t line = context_.base_line;
        std::size_t column = context_.base_column;
        std::size_t limit = std::min(relative, source_.size());
        for (std::size_t i = 0; i < limit; ++i) {
            if (source_[i] == '\n') {
                ++line;
                column = 0;
            } else {
                ++column;
            }
        }
        throw ParseError(message, context_.base_offset + relative, line + 1,
                          column + 1);
    }

    void skip_trivia() {
        while (!eof()) {
            char c = source_[position_];
            if (is_turtle_space(c)) {
                ++position_;
            } else if (c == '#') {
                while (!eof() && source_[position_] != '\n' &&
                       source_[position_] != '\r') {
                    ++position_;
                }
            } else {
                break;
            }
        }
    }

    void expect(char expected) {
        if (peek() != expected) {
            fail(std::string("expected '") + expected + "'", position_);
        }
        ++position_;
    }

    static std::string to_lower(std::string value) {
        std::transform(value.begin(), value.end(), value.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        return value;
    }

    std::string read_ascii_keyword() {
        std::size_t start = position_;
        while (is_ascii_alpha(peek())) ++position_;
        return source_.substr(start, position_ - start);
    }

    int parse_body_kind() {
        if (peek() == '@' || match_bare_directive()) {
            bool at_sign = peek() == '@';
            parse_directive(at_sign);
            return at_sign ? 1 : 2;
        } else {
            parse_triples();
            return 0;
        }
    }

    bool match_bare_directive() {
        static constexpr std::array<std::string_view, 2> names = {"prefix", "base"};
        for (std::string_view name : names) {
            if (position_ + name.size() <= source_.size() &&
                to_lower(source_.substr(position_, name.size())) == name) {
                char after = peek(name.size());
                if (is_turtle_space(after) || after == '\0' || after == ':') {
                    return true;
                }
            }
        }
        return false;
    }

    void parse_directive(bool at_sign) {
        if (peek() == '@') {
            ++position_;
        }
        std::string raw_keyword = read_ascii_keyword();
        std::string keyword = at_sign ? raw_keyword : to_lower(raw_keyword);
        if (keyword != "prefix" && keyword != "base") {
            fail("unknown Turtle directive",
                 at_sign ? position_ - raw_keyword.size() - 1 : position_);
        }
        skip_trivia();

        if (keyword == "prefix") {
            std::string prefix_name;
            if (peek() == ':') {
                ++position_;
                prefix_name.clear();
            } else if (is_name_start(static_cast<unsigned char>(peek()))) {
                prefix_name = read_pn_prefix();
                if (peek() != ':') fail("expected ':' after prefix name", position_);
                ++position_;
            } else {
                fail("expected prefix name or ':'", position_);
            }
            skip_trivia();
            std::string iri = parse_iri_text();
            skip_trivia();
            if (at_sign && peek() != '.') {
                fail("expected '.' after @prefix declaration", position_);
            }
            std::string resolved =
                resolve_iri_reference(context_.base_iri, iri);
            context_.prefixes[prefix_name] = std::move(resolved);
        } else {
            std::string iri = parse_iri_text();
            skip_trivia();
            if (at_sign && peek() != '.') {
                fail("expected '.' after @base declaration", position_);
            }
            context_.base_iri = resolve_iri_reference(context_.base_iri, iri);
        }
    }

    std::string read_pn_prefix() {
        std::size_t start = position_;
        if (!is_ascii_alpha(peek()) && static_cast<unsigned char>(peek()) < 0x80) {
            fail("invalid prefix name", position_);
        }
        while (!eof()) {
            char c = peek();
            unsigned char uc = static_cast<unsigned char>(c);
            if (is_pn_chars_byte(uc) || c == '.' || c == '-') {
                ++position_;
            } else {
                break;
            }
        }
        std::string prefix = source_.substr(start, position_ - start);
        if (!prefix.empty() && prefix.back() == '.') {
            fail("prefix name cannot end with '.'", position_);
        }
        return prefix;
    }

    std::uint32_t read_hex_digits(int count) {
        std::uint32_t value = 0;
        for (int i = 0; i < count; ++i) {
            char c = get_char();
            if (!is_hex_digit(c)) fail("invalid Unicode escape", position_ - 1);
            value = (value << 4) | static_cast<std::uint32_t>(hex_value(c));
        }
        return value;
    }

    void read_string_escape(std::string& output) {
        std::size_t escape_start = position_ - 1;  // Backslash was consumed by caller.
        if (eof()) fail("unterminated escape sequence", escape_start);
        char c = get_char();
        switch (c) {
            case 't': output.push_back('\t'); break;
            case 'b': output.push_back('\b'); break;
            case 'n': output.push_back('\n'); break;
            case 'r': output.push_back('\r'); break;
            case 'f': output.push_back('\f'); break;
            case '"': output.push_back('"'); break;
            case '\'': output.push_back('\''); break;
            case '\\': output.push_back('\\'); break;
            case 'u': {
                std::uint32_t cp = read_hex_digits(4);
                if (cp >= 0xD800 && cp <= 0xDBFF) {
                    if (position_ + 6 <= source_.size() &&
                        source_[position_] == '\\' && source_[position_ + 1] == 'u' &&
                        is_hex_digit(source_[position_ + 2]) &&
                        is_hex_digit(source_[position_ + 3]) &&
                        is_hex_digit(source_[position_ + 4]) &&
                        is_hex_digit(source_[position_ + 5])) {
                        position_ += 2;
                        std::uint32_t low = read_hex_digits(4);
                        if (low < 0xDC00 || low > 0xDFFF) {
                            fail("invalid surrogate pair", escape_start);
                        }
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                    } else {
                        fail("unpaired high surrogate escape", escape_start);
                    }
                } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                    fail("unpaired low surrogate escape", escape_start);
                }
                append_utf8(output, cp);
                break;
            }
            case 'U': {
                std::uint32_t cp = read_hex_digits(8);
                if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
                    fail("invalid Unicode escape", escape_start);
                }
                append_utf8(output, cp);
                break;
            }
            default:
                fail("invalid string escape", escape_start);
        }
    }

    std::string parse_iri_text() {
        std::size_t start = position_;
        expect('<');
        std::string result;
        while (true) {
            if (eof()) fail("unterminated IRI reference", start);
            char c = source_[position_];
            if (c == '>') {
                ++position_;
                break;
            }
            if (c == '\\') {
                std::size_t escape_start = position_;
                ++position_;
                if (eof()) fail("unterminated IRI escape", escape_start);
                char escaped = get_char();
                auto validate_iri_codepoint = [&](std::uint32_t cp) {
                    if (cp <= 0x20 || cp == 0x7F || cp == '"' || cp == '<' ||
                        cp == '>' || cp == '{' || cp == '}' || cp == '|' ||
                        cp == '^' || cp == '`') {
                        fail("escaped character is not allowed in IRI", escape_start);
                    }
                };
                if (escaped == 'u') {
                    std::uint32_t cp = read_hex_digits(4);
                    if (cp >= 0xD800 && cp <= 0xDFFF) fail("invalid surrogate escape", escape_start);
                    validate_iri_codepoint(cp);
                    append_utf8(result, cp);
                } else if (escaped == 'U') {
                    std::uint32_t cp = read_hex_digits(8);
                    if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
                        fail("invalid Unicode escape", escape_start);
                    }
                    validate_iri_codepoint(cp);
                    append_utf8(result, cp);
                } else {
                    fail("invalid IRI escape", escape_start);
                }
                continue;
            }
            unsigned char uc = static_cast<unsigned char>(c);
            if (uc <= 0x20 || uc == 0x7F || c == '"' || c == '<' || c == '{' || c == '}' ||
                c == '|' || c == '^' || c == '`') {
                fail("invalid character in IRI", position_);
            }
            result.push_back(c);
            ++position_;
        }
        return result;
    }

    Term parse_iri_term() {
        std::size_t start = position_;
        std::string reference = parse_iri_text();
        std::string absolute = resolve_iri_reference(context_.base_iri, reference);
        return context_.make_iri(std::move(absolute), absolute_position(start));
    }

    void append_pn_local(std::string& local, bool allow_colon = true) {
        const std::size_t initial_size = local.size();
        while (!eof()) {
            char c = peek();
            if (c == '%' && is_hex_digit(peek(1)) && is_hex_digit(peek(2))) {
                local.append(source_, position_, 3);
                position_ += 3;
            } else if (c == '\\' && position_ + 1 < source_.size()) {
                char escaped = peek(1);
                if (!is_pn_local_escape(escaped)) {
                    fail("invalid prefixed-name escape", position_);
                }
                local.push_back(escaped);
                position_ += 2;
            } else if (is_pn_chars_byte(static_cast<unsigned char>(c))) {
                if (local.empty() && c != '_' && !is_ascii_alpha(c) &&
                    !is_ascii_digit(c) && static_cast<unsigned char>(c) < 0x80) {
                    fail("invalid start of prefixed local name", position_);
                }
                local.push_back(c);
                ++position_;
            } else if (c == ':') {
                if (!allow_colon) {
                    fail("colon is not allowed in a blank node label", position_);
                }
                local.push_back(c);
                ++position_;
            } else if (c == '-') {
                if (local.size() == initial_size) {
                    fail("prefixed local name cannot begin with '-'", position_);
                }
                local.push_back(c);
                ++position_;
            } else if (c == '.' && pn_dot_can_continue(peek(1))) {
                if (local.size() == initial_size) {
                    fail("prefixed local name cannot begin with '.'", position_);
                }
                local.push_back(c);
                ++position_;
            } else {
                break;
            }
        }
    }

    std::string read_pn_local() {
        std::string local;
        append_pn_local(local);
        return local;
    }

    Term parse_prefixed_name() {
        std::size_t start = position_;
        std::string prefix;
        if (peek() == ':') {
            ++position_;
        } else {
            prefix = read_pn_prefix();
            if (peek() != ':') fail("expected ':' in prefixed name", position_);
            ++position_;
        }
        auto it = context_.prefixes.find(prefix);
        if (it == context_.prefixes.end()) {
            fail("undefined prefix '" + prefix + "'", start);
        }
        Term term;
        term.kind = TermKind::Iri;
        term.offset = absolute_position(start);
        term.value.reserve(it->second.size() + 24);
        term.value = it->second;
        append_pn_local(term.value);
        return term;
    }

    Term parse_resource() {
        skip_trivia();
        if (peek() == '<') return parse_iri_term();
        if (peek() == '_') fail("blank node is not a valid predicate", position_);
        return parse_prefixed_name();
    }

    Term parse_blank_label() {
        std::size_t start = position_;
        if (peek() != '_' || peek(1) != ':') fail("invalid blank node label", position_);
        position_ += 2;
        std::string label;
        append_pn_local(label, false);
        if (label.empty()) fail("blank node label is empty", position_);
        return context_.make_explicit_blank(std::move(label), absolute_position(start));
    }

    bool match_keyword(std::string_view keyword) {
        if (source_.compare(position_, keyword.size(), keyword) != 0) return false;
        char after = peek(keyword.size());
        unsigned char uc = static_cast<unsigned char>(after);
        if (is_pn_chars_byte(uc) || after == ':') return false;
        position_ += keyword.size();
        return true;
    }

    Term parse_boolean() {
        std::size_t start = position_;
        std::string value;
        if (match_keyword("true")) value = "true";
        else if (match_keyword("false")) value = "false";
        else fail("invalid boolean literal", position_);
        Term term;
        term.kind = TermKind::Literal;
        term.value = std::move(value);
        term.datatype = std::string(XSD_BOOLEAN);
        term.offset = absolute_position(start);
        return term;
    }

    Term parse_number() {
        std::size_t start = position_;
        if (peek() == '+' || peek() == '-') ++position_;
        std::size_t integer_start = position_;
        while (is_ascii_digit(peek())) ++position_;
        std::size_t integer_digits = position_ - integer_start;

        bool has_dot = false;
        std::size_t fraction_digits = 0;
        char after_dot = peek(1);
        if (peek() == '.' &&
            (is_ascii_digit(after_dot) || after_dot == 'e' || after_dot == 'E')) {
            has_dot = true;
            ++position_;
            std::size_t fraction_start = position_;
            while (is_ascii_digit(peek())) ++position_;
            fraction_digits = position_ - fraction_start;
        }

        bool has_exponent = false;
        if (peek() == 'e' || peek() == 'E') {
            has_exponent = true;
            ++position_;
            if (peek() == '+' || peek() == '-') ++position_;
            std::size_t exponent_start = position_;
            while (is_ascii_digit(peek())) ++position_;
            if (position_ == exponent_start) fail("invalid numeric exponent", start);
        }

        if (integer_digits == 0 && !(has_dot && fraction_digits > 0)) {
            fail("invalid numeric literal", start);
        }
        std::string lexical = source_.substr(start, position_ - start);
        std::string datatype;
        if (has_exponent) datatype = std::string(XSD_DOUBLE);
        else if (has_dot && fraction_digits > 0) datatype = std::string(XSD_DECIMAL);
        else datatype = std::string(XSD_INTEGER);

        Term term;
        term.kind = TermKind::Literal;
        term.value = std::move(lexical);
        term.datatype = std::move(datatype);
        term.offset = absolute_position(start);
        return term;
    }

    static bool valid_language_tag(const std::string& tag) {
        std::size_t i = 0;
        if (tag.empty() || !is_ascii_alpha(tag[i])) return false;
        while (i < tag.size() && is_ascii_alpha(tag[i])) ++i;
        while (i < tag.size()) {
            if (tag[i] != '-') return false;
            ++i;
            std::size_t start = i;
            while (i < tag.size() && (is_ascii_alpha(tag[i]) || is_ascii_digit(tag[i]))) {
                ++i;
            }
            if (i == start) return false;
        }
        return true;
    }

    Term parse_literal() {
        std::size_t start = position_;
        char quote = peek();
        bool triple = peek(1) == quote && peek(2) == quote;
        if (triple) position_ += 3;
        else ++position_;

        std::string value;
        while (true) {
            if (eof()) fail("unterminated literal", start);
            char c = source_[position_++];
            if (c == '\\') {
                read_string_escape(value);
                continue;
            }
            if (triple) {
                if (c == quote) {
                    int runs = 1;
                    while (runs < 3 && peek() == quote) {
                        ++position_;
                        ++runs;
                    }
                    if (runs == 3) break;
                    value.append(static_cast<std::size_t>(runs), quote);
                    continue;
                }
                value.push_back(c);
            } else {
                if (c == quote) break;
                if (c == '\n' || c == '\r') {
                    fail("raw line ending in single-line literal", position_ - 1);
                }
                value.push_back(c);
            }
        }

        Term term;
        term.kind = TermKind::Literal;
        term.value = std::move(value);
        term.offset = absolute_position(start);
        skip_trivia();

        if (peek() == '@') {
            std::size_t tag_start = position_;
            ++position_;
            std::string tag;
            while (is_ascii_alpha(peek()) || is_ascii_digit(peek()) || peek() == '-') {
                tag.push_back(source_[position_++]);
            }
            if (!valid_language_tag(tag)) fail("invalid language tag", tag_start + 1);
            term.language = std::move(tag);
        } else if (peek() == '^' && peek(1) == '^') {
            position_ += 2;
            skip_trivia();
            Term datatype = parse_resource();
            if (datatype.kind != TermKind::Iri) fail("literal datatype must be an IRI", position_);
            term.datatype = std::move(datatype.value);
        }
        return term;
    }

    Term parse_blank_property_list() {
        std::size_t open = position_;
        expect('[');
        skip_trivia();
        Term blank = context_.make_anonymous(absolute_position(open));
        if (peek() == ']') {
            ++position_;
            return blank;
        }
        parse_predicate_object_list(blank);
        skip_trivia();
        if (peek() != ']') fail("expected ']' closing blank node property list", position_);
        ++position_;
        return blank;
    }

    Term parse_collection() {
        std::size_t open = position_;
        expect('(');
        skip_trivia();
        if (peek() == ')') {
            ++position_;
            return context_.make_iri(std::string(RDF_NIL), absolute_position(open));
        }

        Term head;
        bool have_head = false;
        bool have_previous = false;
        Term previous_cell;
        while (true) {
            skip_trivia();
            if (eof()) fail("unterminated collection", open);
            std::size_t item_start = position_;
            Term cell = context_.make_anonymous(absolute_position(item_start));
            if (!have_head) {
                head = cell;
                have_head = true;
            }
            if (have_previous) {
                context_.emit(Triple{previous_cell,
                                     context_.make_iri(std::string(RDF_REST), 0), cell});
            }
            Term item = parse_object();
            context_.emit(Triple{cell,
                                 context_.make_iri(std::string(RDF_FIRST), 0), item});
            previous_cell = cell;
            have_previous = true;
            skip_trivia();
            if (peek() == ')') {
                ++position_;
                context_.emit(Triple{cell,
                                     context_.make_iri(std::string(RDF_REST), 0),
                                     context_.make_iri(std::string(RDF_NIL), 0)});
                return head;
            }
        }
    }

    Term parse_subject() {
        skip_trivia();
        char c = peek();
        if (c == '[') return parse_blank_property_list();
        if (c == '(') return parse_collection();
        if (c == '<') return parse_iri_term();
        if (c == '_' && peek(1) == ':') return parse_blank_label();
        return parse_prefixed_name();
    }

    Term parse_object() {
        skip_trivia();
        char c = peek();
        if (c == '[') return parse_blank_property_list();
        if (c == '(') return parse_collection();
        if (c == '<') return parse_iri_term();
        if (c == '"' || c == '\'') return parse_literal();
        if (c == '_' && peek(1) == ':') return parse_blank_label();
        if (c == 't' && match_keyword("true")) {
            Term term;
            term.kind = TermKind::Literal;
            term.value = "true";
            term.datatype = std::string(XSD_BOOLEAN);
            term.offset = absolute_position(position_ - 4);
            return term;
        }
        if (c == 'f' && match_keyword("false")) {
            Term term;
            term.kind = TermKind::Literal;
            term.value = "false";
            term.datatype = std::string(XSD_BOOLEAN);
            term.offset = absolute_position(position_ - 5);
            return term;
        }
        if (is_ascii_digit(c) || c == '+' || c == '-' ||
            (c == '.' && is_ascii_digit(peek(1)))) {
            return parse_number();
        }
        return parse_prefixed_name();
    }

    Term parse_predicate() {
        skip_trivia();
        if (peek() == 'a') {
            char after = peek(1);
            unsigned char uc = static_cast<unsigned char>(after);
            if (after == '\0' || is_turtle_space(after) || after == ';' ||
                after == ',' || after == '.' || after == ']' || after == ')' ||
                (!is_pn_chars_byte(uc) && after != ':')) {
                std::size_t start = position_;
                ++position_;
                return context_.make_iri(std::string(RDF_TYPE), absolute_position(start));
            }
        }
        return parse_resource();
    }

    void parse_predicate_object_list(const Term& subject) {
        bool parsed_pair = false;
        while (true) {
            skip_trivia();
            if (eof() || peek() == ']' || peek() == ')' || peek() == '.') {
                if (!parsed_pair) {
                    fail("expected predicate and object in predicate-object list", position_);
                }
                break;
            }
            Term predicate = parse_predicate();
            skip_trivia();
            Term object = parse_object();
            context_.emit(Triple{subject, predicate, object});
            parsed_pair = true;

            skip_trivia();
            while (peek() == ',') {
                ++position_;
                skip_trivia();
                Term additional = parse_object();
                context_.emit(Triple{subject, predicate, additional});
                skip_trivia();
            }

            if (peek() != ';') break;
            ++position_;
            skip_trivia();
            while (peek() == ';') {
                ++position_;
                skip_trivia();
            }
            if (eof() || peek() == ']' || peek() == ')' || peek() == '.') break;
        }
    }

    void parse_triples() {
        skip_trivia();
        bool bracket_as_sole_subject = peek() == '[';
        Term subject = parse_subject();
        skip_trivia();
        if (bracket_as_sole_subject && peek() == '.') return;
        parse_predicate_object_list(subject);
    }
};

void advance_position(ParseContext& context, std::string_view consumed) {
    for (char c : consumed) {
        if (c == '\n') {
            ++context.base_line;
            context.base_column = 0;
        } else {
            ++context.base_column;
        }
    }
    context.base_offset += consumed.size();
}

}  // namespace

bool Term::operator==(const Term& other) const {
    if (kind != other.kind) return false;
    if (kind == TermKind::Blank) return blank == other.blank;
    return value == other.value && language == other.language &&
           datatype == other.datatype;
}

ParseError::ParseError(std::string message, std::size_t offset_, std::size_t line_,
                       std::size_t column_)
    : std::runtime_error(message), offset(offset_), line(line_), column(column_) {}

std::string resolve_iri_reference(std::string_view base, std::string_view reference) {
    UriParts base_parts = parse_uri_parts(base);
    UriParts ref_parts = parse_uri_parts(reference);
    UriParts target;
    target.scheme = base_parts.scheme;

    if (!ref_parts.scheme.empty()) {
        target = ref_parts;
        target.path = remove_dot_segments(target.path);
        return serialize_uri(target);
    }

    target.has_authority = base_parts.has_authority;
    target.authority = base_parts.authority;

    if (ref_parts.has_authority) {
        target.has_authority = true;
        target.authority = ref_parts.authority;
        target.path = remove_dot_segments(ref_parts.path);
        target.has_query = ref_parts.has_query;
        target.query = ref_parts.query;
    } else if (ref_parts.path.empty()) {
        target.path = base_parts.path;
        if (ref_parts.has_query) {
            target.has_query = true;
            target.query = ref_parts.query;
        } else {
            target.has_query = base_parts.has_query;
            target.query = base_parts.query;
        }
    } else {
        if (ref_parts.path[0] == '/') {
            target.path = remove_dot_segments(ref_parts.path);
        } else {
            std::string merged;
            if (base_parts.has_authority && base_parts.path.empty()) {
                merged = "/" + ref_parts.path;
            } else {
                std::size_t slash = base_parts.path.rfind('/');
                std::string prefix =
                    slash == std::string::npos ? std::string()
                                               : base_parts.path.substr(0, slash + 1);
                merged = prefix + ref_parts.path;
            }
            target.path = remove_dot_segments(merged);
        }
        target.has_query = ref_parts.has_query;
        target.query = ref_parts.query;
    }

    target.has_fragment = ref_parts.has_fragment;
    target.fragment = ref_parts.fragment;
    return serialize_uri(target);
}

std::string term_to_ntriples(const Term& term) {
    std::string result;
    append_term_ntriples(result, term);
    return result;
}

void append_term_ntriples(std::string& result, const Term& term) {
    switch (term.kind) {
        case TermKind::Iri:
            result.push_back('<');
            result += term.value;
            result.push_back('>');
            break;
        case TermKind::Blank: {
            result += "_:t";
            result.push_back(term.blank.explicit_label ? '1' : '0');
            char digits[32];
            auto [end, error] = std::to_chars(digits, digits + sizeof(digits),
                                              term.blank.serial);
            (void)error;
            result.append(digits, static_cast<std::size_t>(end - digits));
            break;
        }
        case TermKind::Literal:
            result.push_back('"');
            append_nt_escaped(result, term.value);
            result.push_back('"');
            if (!term.language.empty()) {
                result.push_back('@');
                result += term.language;
            } else if (!term.datatype.empty()) {
                result += "^^<";
                result += term.datatype;
                result.push_back('>');
            }
            break;
    }
}

std::string triple_to_ntriples(const Triple& triple) {
    std::string result;
    append_triple_ntriples(result, triple);
    return result;
}

void append_triple_ntriples(std::string& result, const Triple& triple) {
    append_term_ntriples(result, triple.subject);
    result.push_back(' ');
    append_term_ntriples(result, triple.predicate);
    result.push_back(' ');
    append_term_ntriples(result, triple.object);
    result += " .\n";
}

std::string canonical_term_key(const Term& term) {
    switch (term.kind) {
        case TermKind::Iri:
            return "I\x1f" + term.value;
        case TermKind::Blank:
            return "B\x1f" + std::string(term.blank.explicit_label ? "E" : "A") +
                   "\x1f" + std::to_string(term.blank.serial);
        case TermKind::Literal:
            return "L\x1f" + std::to_string(term.value.size()) + "\x1f" + term.value +
                   "\x1f" + term.language + "\x1f" + term.datatype;
    }
    return "?";
}

std::string canonical_triple_key(const Triple& triple) {
    return canonical_term_key(triple.subject) + "\x1e" +
           canonical_term_key(triple.predicate) + "\x1e" +
           canonical_term_key(triple.object);
}

struct StreamParser::Impl {
    ParseContext context;
    std::string buffer;
    std::size_t frame_start = 0;
    StatementFramer framer;
    std::uint64_t bytes_seen = 0;
    std::size_t peak_statement_bytes = 0;
    bool finished = false;
    std::string last_error;
};

StreamParser::StreamParser() : StreamParser(Options{}, TripleSink{}) {}

StreamParser::StreamParser(Options options)
    : StreamParser(std::move(options), TripleSink{}) {}

StreamParser::StreamParser(Options options, TripleSink sink)
    : impl_(std::make_unique<Impl>()) {
    impl_->context.options = std::move(options);
    impl_->context.base_iri = impl_->context.options.base_iri;
    impl_->context.sink = std::move(sink);
}

StreamParser::~StreamParser() = default;

std::uint64_t StreamParser::triple_count() const noexcept {
    return impl_->context.triple_count;
}

std::size_t StreamParser::bytes_seen() const noexcept { return impl_->bytes_seen; }

std::size_t StreamParser::active_statement_bytes() const noexcept {
    return impl_->buffer.size() - impl_->frame_start;
}

std::size_t StreamParser::peak_statement_bytes() const noexcept {
    return impl_->peak_statement_bytes;
}

const std::string& StreamParser::error_message() const noexcept {
    return impl_->last_error;
}

void StreamParser::feed(std::string_view chunk) {
    if (impl_->finished) {
        throw ParseError("feed() called after finish()", impl_->bytes_seen, 1, 1);
    }
    impl_->bytes_seen += chunk.size();
    impl_->buffer.append(chunk.data(), chunk.size());

    while (true) {
        std::size_t end = impl_->buffer.size();
        std::optional<std::size_t> dot = impl_->framer.scan(impl_->buffer, end);
        if (!dot) {
            impl_->framer.scanned = end;
            break;
        }

        std::size_t dot_index = *dot;
        std::string unit = impl_->buffer.substr(
            impl_->frame_start, dot_index - impl_->frame_start + 1);
        try {
            UnitParser parser(unit, impl_->context);
            parser.parse_unit();
        } catch (const ParseError& error) {
            impl_->last_error = error.what();
            throw;
        }

        advance_position(impl_->context, unit);
        impl_->peak_statement_bytes =
            std::max(impl_->peak_statement_bytes, unit.size());
        impl_->frame_start = dot_index + 1;
        impl_->framer.reset();
        impl_->framer.scanned = impl_->frame_start;
    }

    if (impl_->frame_start == impl_->buffer.size()) {
        impl_->buffer.clear();
        impl_->frame_start = 0;
        impl_->framer.reset();
        impl_->framer.scanned = 0;
    } else if (impl_->frame_start > 0) {
        std::size_t shift = impl_->frame_start;
        impl_->buffer.erase(0, shift);
        impl_->frame_start = 0;
        if (impl_->framer.scanned >= shift) impl_->framer.scanned -= shift;
        else impl_->framer.scanned = 0;
        if (impl_->framer.deferred_dot != std::numeric_limits<std::size_t>::max()) {
            if (impl_->framer.deferred_dot >= shift) {
                impl_->framer.deferred_dot -= shift;
            } else {
                impl_->framer.deferred_dot =
                    std::numeric_limits<std::size_t>::max();
            }
        }
    }
    impl_->peak_statement_bytes =
        std::max(impl_->peak_statement_bytes, impl_->buffer.size());
}

void StreamParser::finish() {
    if (impl_->finished) return;
    impl_->finished = true;
    if (!impl_->buffer.empty()) {
        std::string residual =
            impl_->buffer.substr(impl_->frame_start);
        try {
            UnitParser parser(residual, impl_->context);
            parser.parse_unit();
        } catch (const ParseError& error) {
            impl_->last_error = error.what();
            throw;
        }
        advance_position(impl_->context, residual);
        impl_->buffer.clear();
        impl_->frame_start = 0;
    }
}

std::vector<Triple> parse_document(std::string_view input, const Options& options) {
    std::vector<Triple> triples;
    triples.reserve(input.size() / 48 + 1);
    StreamParser parser(options, [&](const Triple& triple) {
        triples.push_back(triple);
    });
    parser.feed(input);
    parser.finish();
    return triples;
}

}  // namespace turtle_stream
