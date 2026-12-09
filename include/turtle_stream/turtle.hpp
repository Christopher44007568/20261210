#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace turtle_stream {

enum class TermKind : std::uint8_t { Iri, Literal, Blank };

struct BlankRef {
    bool explicit_label = false;
    std::uint64_t serial = 0;
    std::string label;  // For explicit labels; canonical display label for anonymous.

    bool operator==(const BlankRef& other) const {
        return explicit_label == other.explicit_label && serial == other.serial;
    }
    bool operator!=(const BlankRef& other) const { return !(*this == other); }
};

struct Term {
    TermKind kind = TermKind::Iri;
    std::string value;       // IRI: absolute IRI. Literal: decoded lexical form. Blank: unused.
    std::string language;    // Literal language tag, without '@'.
    std::string datatype;    // Literal absolute datatype IRI.
    BlankRef blank;
    std::size_t offset = 0;  // Absolute byte offset of the term's first source byte.

    bool operator==(const Term& other) const;
};

struct Triple {
    Term subject;
    Term predicate;
    Term object;
};

using TripleSink = std::function<void(const Triple&)>;

struct Options {
    // Base used for relative IRIREFs and relative @base declarations. A stable
    // synthetic URN keeps one-chunk and fragmented runs deterministic when no
    // document location is supplied.
    std::string base_iri = "tag:turtle-stream-parser:default-base";
};

class ParseError : public std::runtime_error {
public:
    ParseError(std::string message, std::size_t offset, std::size_t line,
               std::size_t column);

    const std::size_t offset;
    const std::size_t line;
    const std::size_t column;
};

// Stateful incremental Turtle reader.  A triple is delivered only after the
// complete statement containing it has been framed and parsed.  Chunk
// boundaries never affect source offsets, prefix resolution, or blank identity.
class StreamParser {
public:
    StreamParser();
    explicit StreamParser(Options options);
    StreamParser(Options options, TripleSink sink);
    ~StreamParser();

    void feed(std::string_view chunk);
    void finish();

    std::uint64_t triple_count() const noexcept;
    std::size_t bytes_seen() const noexcept;
    std::size_t active_statement_bytes() const noexcept;
    std::size_t peak_statement_bytes() const noexcept;
    const std::string& error_message() const noexcept;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

std::vector<Triple> parse_document(std::string_view input,
                                   const Options& options = {});

std::string term_to_ntriples(const Term& term);
std::string triple_to_ntriples(const Triple& triple);
void append_term_ntriples(std::string& output, const Term& term);
void append_triple_ntriples(std::string& output, const Triple& triple);
std::string canonical_term_key(const Term& term);
std::string canonical_triple_key(const Triple& triple);

// Resolve an RFC 3986 reference against an absolute base.  Exposed for tests and
// callers that need the same relative-resource semantics as the parser.
std::string resolve_iri_reference(std::string_view base, std::string_view reference);

}  // namespace turtle_stream
