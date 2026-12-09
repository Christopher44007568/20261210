#include "turtle_stream/turtle.hpp"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <map>
#include <random>
#include <set>
#include <sstream>
#include <string>
#include <vector>

using namespace turtle_stream;

namespace {

int g_checks = 0;
int g_failures = 0;

#define CHECK(condition)                                                                          \
    do {                                                                                         \
        ++g_checks;                                                                              \
        if (!(condition)) {                                                                      \
            ++g_failures;                                                                        \
            std::cerr << "CHECK failed at " << __FILE__ << ':' << __LINE__ << ": " #condition   \
                      << '\n';                                                                   \
        }                                                                                        \
    } while (0)

#define CHECK_EQ(actual, expected)                                                               \
    do {                                                                                         \
        ++g_checks;                                                                              \
        if (!((actual) == (expected))) {                                                         \
            ++g_failures;                                                                        \
            std::cerr << "CHECK_EQ failed at " << __FILE__ << ':' << __LINE__ << ": " #actual   \
                      << " == " #expected << '\n';                                               \
        }                                                                                        \
    } while (0)

std::vector<std::string> sorted_keys(const std::vector<Triple>& triples) {
    std::vector<std::string> keys;
    keys.reserve(triples.size());
    for (const Triple& triple : triples) keys.push_back(canonical_triple_key(triple));
    std::sort(keys.begin(), keys.end());
    return keys;
}

std::vector<std::string> parse_keys(const std::string& source,
                                    const Options& options = Options{}) {
    return sorted_keys(parse_document(source, options));
}

std::vector<std::string> chunk_keys_fixed(const std::string& source,
                                          const std::vector<std::size_t>& sizes,
                                          const Options& options = Options{}) {
    std::vector<Triple> triples;
    StreamParser parser(options, [&](const Triple& triple) { triples.push_back(triple); });
    std::size_t offset = 0;
    std::size_t index = 0;
    while (offset < source.size()) {
        std::size_t size = sizes[index++ % sizes.size()];
        size = std::min(size, source.size() - offset);
        parser.feed(std::string_view(source.data() + offset, size));
        offset += size;
    }
    parser.finish();
    return sorted_keys(triples);
}

std::vector<std::string> chunk_keys_random(const std::string& source, std::uint64_t seed,
                                           std::size_t max_chunk,
                                           const Options& options = Options{}) {
    std::vector<Triple> triples;
    StreamParser parser(options, [&](const Triple& triple) { triples.push_back(triple); });
    std::mt19937_64 rng(seed);
    std::size_t offset = 0;
    while (offset < source.size()) {
        std::size_t size = static_cast<std::size_t>(rng() % max_chunk) + 1;
        size = std::min(size, source.size() - offset);
        parser.feed(std::string_view(source.data() + offset, size));
        offset += size;
    }
    parser.finish();
    return sorted_keys(triples);
}

struct ErrorInfo {
    bool thrown = false;
    std::size_t offset = 0;
    std::size_t line = 0;
    std::size_t column = 0;
    std::string message;
};

ErrorInfo capture_whole_error(const std::string& source, const Options& options = Options{}) {
    try {
        parse_document(source, options);
    } catch (const ParseError& error) {
        return {true, error.offset, error.line, error.column, error.what()};
    }
    return {};
}

ErrorInfo capture_chunk_error_fixed(const std::string& source,
                                    const std::vector<std::size_t>& sizes,
                                    const Options& options = Options{}) {
    StreamParser parser(options, [](const Triple&) {});
    try {
        std::size_t offset = 0;
        std::size_t index = 0;
        while (offset < source.size()) {
            std::size_t size = sizes[index++ % sizes.size()];
            size = std::min(size, source.size() - offset);
            parser.feed(std::string_view(source.data() + offset, size));
            offset += size;
        }
        parser.finish();
    } catch (const ParseError& error) {
        return {true, error.offset, error.line, error.column, error.what()};
    }
    return {};
}

ErrorInfo capture_chunk_error_random(const std::string& source, std::uint64_t seed,
                                     std::size_t max_chunk,
                                     const Options& options = Options{}) {
    StreamParser parser(options, [](const Triple&) {});
    std::mt19937_64 rng(seed);
    try {
        std::size_t offset = 0;
        while (offset < source.size()) {
            std::size_t size = static_cast<std::size_t>(rng() % max_chunk) + 1;
            size = std::min(size, source.size() - offset);
            parser.feed(std::string_view(source.data() + offset, size));
            offset += size;
        }
        parser.finish();
    } catch (const ParseError& error) {
        return {true, error.offset, error.line, error.column, error.what()};
    }
    return {};
}

bool throws_parse_error(const std::string& source, const Options& options = Options{}) {
    try {
        parse_document(source, options);
    } catch (const ParseError&) {
        return true;
    }
    return false;
}

std::vector<const Triple*> with_predicate(const std::vector<Triple>& graph,
                                          std::string_view predicate) {
    std::vector<const Triple*> result;
    for (const Triple& triple : graph) {
        if (triple.predicate.kind == TermKind::Iri && triple.predicate.value == predicate) {
            result.push_back(&triple);
        }
    }
    return result;
}

const Triple* find_triple(const std::vector<Triple>& graph, const Term& subject,
                         std::string_view predicate) {
    for (const Triple& triple : graph) {
        if (triple.subject == subject && triple.predicate.kind == TermKind::Iri &&
            triple.predicate.value == predicate) {
            return &triple;
        }
    }
    return nullptr;
}

void test_prefix_base_and_relative() {
    const std::string source =
        "@prefix ex: <http://example.com/ns/> .\n"
        "@base <http://example.com/base/> .\n"
        "ex:alice ex:name \"Alice\"@en ; ex:age 30 ; ex:home <people/alice> .\n";
    std::vector<Triple> graph = parse_document(source);
    CHECK_EQ(graph.size(), 3u);

    std::vector<std::string> nt;
    for (const Triple& triple : graph) nt.push_back(triple_to_ntriples(triple));
    std::sort(nt.begin(), nt.end());
    CHECK_EQ(nt[0],
             "<http://example.com/ns/alice> <http://example.com/ns/age> "
             "\"30\"^^<http://www.w3.org/2001/XMLSchema#integer> .\n");
    CHECK_EQ(nt[1],
             "<http://example.com/ns/alice> <http://example.com/ns/home> "
             "<http://example.com/base/people/alice> .\n");
    CHECK_EQ(nt[2],
             "<http://example.com/ns/alice> <http://example.com/ns/name> "
             "\"Alice\"@en .\n");

    CHECK_EQ(resolve_iri_reference("http://example.org/root/", "a/b"),
             "http://example.org/root/a/b");
    CHECK_EQ(resolve_iri_reference("http://example.org/root", "a"),
             "http://example.org/a");
    CHECK_EQ(resolve_iri_reference("http://example.org/a/b/", "../c"),
             "http://example.org/a/c");
    CHECK_EQ(resolve_iri_reference("http://example.org/a/b/", "//cdn.example/x"),
             "http://cdn.example/x");

    Options options;
    options.base_iri = "http://initial.example/start/";
    const std::string relative_base = "@base <rel/> . <x> <p> <y> .";
    graph = parse_document(relative_base, options);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].subject.value, "http://initial.example/start/rel/x");
    CHECK_EQ(graph[0].object.value, "http://initial.example/start/rel/y");
}

void test_duplicate_prefix_does_not_rewrite_committed() {
    const std::string first =
        "@prefix ex: <http://old.example/> .\n"
        "ex:a ex:p ex:old .\n";
    const std::string second =
        "@prefix ex: <http://new.example/> .\n"
        "ex:b ex:p ex:new .\n";

    std::vector<Triple> collected;
    StreamParser parser(Options{}, [&](const Triple& triple) {
        collected.push_back(triple);
    });
    parser.feed(first);
    CHECK_EQ(collected.size(), 1u);
    CHECK_EQ(collected[0].subject.value, "http://old.example/a");
    CHECK_EQ(collected[0].predicate.value, "http://old.example/p");
    CHECK_EQ(collected[0].object.value, "http://old.example/old");

    parser.feed(second);
    parser.finish();
    CHECK_EQ(collected.size(), 2u);
    CHECK_EQ(collected[0].object.value, "http://old.example/old");
    CHECK_EQ(collected[1].subject.value, "http://new.example/b");
    CHECK_EQ(collected[1].predicate.value, "http://new.example/p");
    CHECK_EQ(collected[1].object.value, "http://new.example/new");

    const std::string whole = first + second;
    CHECK(sorted_keys(collected) == parse_keys(whole));
}

void test_blank_identity() {
    const std::string one_empty = "@prefix ex: <http://ex/> . [] ex:p ex:o .";
    std::vector<Triple> graph = parse_document(one_empty);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].subject.kind, TermKind::Blank);
    CHECK(!graph[0].subject.blank.explicit_label);
    CHECK_EQ(graph[0].subject.blank.serial, 1u);

    const std::string property_list =
        "@prefix ex: <http://ex/> . [ ex:p ex:o ; ex:q ex:r ] .";
    graph = parse_document(property_list);
    CHECK_EQ(graph.size(), 2u);
    CHECK(graph[0].subject == graph[1].subject);
    CHECK_EQ(graph[0].subject.blank.serial, 1u);
    CHECK_EQ(graph[0].object.value, "http://ex/o");
    CHECK_EQ(graph[1].object.value, "http://ex/r");

    const std::string two_distinct = "@prefix ex: <http://ex/> . [] ex:p [] .";
    graph = parse_document(two_distinct);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].subject.kind, TermKind::Blank);
    CHECK_EQ(graph[0].object.kind, TermKind::Blank);
    CHECK(graph[0].subject.blank != graph[0].object.blank);
    CHECK_EQ(graph[0].subject.blank.serial, 1u);
    CHECK_EQ(graph[0].object.blank.serial, 2u);

    const std::string explicit_reuse =
        "@prefix ex: <http://ex/> . _:x ex:p ex:o . _:x ex:q _:y .";
    graph = parse_document(explicit_reuse);
    CHECK_EQ(graph.size(), 2u);
    CHECK_EQ(graph[0].subject.blank.explicit_label, true);
    CHECK_EQ(graph[1].subject.blank.explicit_label, true);
    CHECK(graph[0].subject == graph[1].subject);
    CHECK(graph[0].subject.blank.serial == graph[1].subject.blank.serial);
    CHECK_EQ(graph[1].object.kind, TermKind::Blank);
    CHECK(graph[1].object.blank != graph[0].subject.blank);

    const std::string nested =
        "@prefix ex: <http://ex/> . "
        "ex:outer ex:has [ ex:name \"Alice\" ; ex:age 30 ] .";
    graph = parse_document(nested);
    CHECK_EQ(graph.size(), 3u);
    bool found_outer = false;
    Term nested_blank;
    for (const Triple& triple : graph) {
        if (triple.subject.value == "http://ex/outer" &&
            triple.predicate.value == "http://ex/has") {
            found_outer = true;
            nested_blank = triple.object;
        }
    }
    CHECK(found_outer);
    CHECK_EQ(nested_blank.kind, TermKind::Blank);
    const Triple* name = find_triple(graph, nested_blank, "http://ex/name");
    const Triple* age = find_triple(graph, nested_blank, "http://ex/age");
    CHECK(name != nullptr);
    CHECK(age != nullptr);
    if (name) CHECK_EQ(name->object.value, "Alice");
    if (age) CHECK_EQ(age->object.value, "30");
}

void test_multiline_literals_and_language() {
    const std::string source =
        "@prefix ex: <http://ex/> .\n"
        "ex:a ex:text \"\"\"line one\nline two\\n\\u00e9\"\"\" ;\n"
        "       ex:single 'it\\'s \"quoted\"' ;\n"
        "       ex:lang \"Hello\"@en-US ;\n"
        "       ex:plain \"plain\" .\n";
    std::vector<Triple> graph = parse_document(source);
    CHECK_EQ(graph.size(), 4u);

    std::map<std::string, const Triple*> by_predicate;
    for (const Triple& triple : graph) by_predicate[triple.predicate.value] = &triple;
    CHECK(by_predicate.count("http://ex/text"));
    CHECK(by_predicate.count("http://ex/single"));
    CHECK(by_predicate.count("http://ex/lang"));
    CHECK(by_predicate.count("http://ex/plain"));
    if (by_predicate.count("http://ex/text")) {
        CHECK_EQ(by_predicate["http://ex/text"]->object.value,
                 "line one\nline two\n\xc3\xa9");
    }
    if (by_predicate.count("http://ex/single")) {
        CHECK_EQ(by_predicate["http://ex/single"]->object.value, "it's \"quoted\"");
    }
    if (by_predicate.count("http://ex/lang")) {
        const Term& literal = by_predicate["http://ex/lang"]->object;
        CHECK_EQ(literal.value, "Hello");
        CHECK_EQ(literal.language, "en-US");
        CHECK(literal.datatype.empty());
    }
    if (by_predicate.count("http://ex/plain")) {
        const Term& literal = by_predicate["http://ex/plain"]->object;
        CHECK_EQ(literal.value, "plain");
        CHECK(literal.language.empty());
        CHECK(literal.datatype.empty());
    }
}

void test_collections() {
    const std::string source =
        "@prefix ex: <http://ex/> .\n"
        "ex:list ex:items ( ex:a \"b\" 3 ) .\n";
    std::vector<Triple> graph = parse_document(source);
    CHECK_EQ(graph.size(), 7u);

    const std::vector<const Triple*> firsts =
        with_predicate(graph, "http://www.w3.org/1999/02/22-rdf-syntax-ns#first");
    const std::vector<const Triple*> rests =
        with_predicate(graph, "http://www.w3.org/1999/02/22-rdf-syntax-ns#rest");
    CHECK_EQ(firsts.size(), 3u);
    CHECK_EQ(rests.size(), 3u);

    Term cell1 = firsts[0]->subject;
    Term cell2;
    Term cell3;
    for (const Triple* rest : rests) {
        if (rest->subject == cell1) cell2 = rest->object;
    }
    for (const Triple* rest : rests) {
        if (rest->subject == cell2) cell3 = rest->object;
    }
    CHECK_EQ(cell1.kind, TermKind::Blank);
    CHECK_EQ(cell2.kind, TermKind::Blank);
    CHECK_EQ(cell3.kind, TermKind::Blank);
    CHECK(cell1.blank != cell2.blank);
    CHECK(cell2.blank != cell3.blank);
    CHECK(cell1.blank != cell3.blank);

    bool found_a = false, found_b = false, found_three = false;
    bool nil_rest = false;
    for (const Triple& triple : graph) {
        if (triple.predicate.value == "http://www.w3.org/1999/02/22-rdf-syntax-ns#first") {
            if (triple.object.value == "http://ex/a") found_a = true;
            if (triple.object.value == "b" && triple.object.kind == TermKind::Literal)
                found_b = true;
            if (triple.object.value == "3" &&
                triple.object.datatype == "http://www.w3.org/2001/XMLSchema#integer")
                found_three = true;
        }
        if (triple.predicate.value == "http://www.w3.org/1999/02/22-rdf-syntax-ns#rest" &&
            triple.object.kind == TermKind::Iri &&
            triple.object.value == "http://www.w3.org/1999/02/22-rdf-syntax-ns#nil") {
            nil_rest = true;
            CHECK(triple.subject == cell3);
        }
    }
    CHECK(found_a);
    CHECK(found_b);
    CHECK(found_three);
    CHECK(nil_rest);

    const Triple* outer = nullptr;
    for (const Triple& triple : graph) {
        if (triple.subject.value == "http://ex/list" &&
            triple.predicate.value == "http://ex/items") {
            outer = &triple;
        }
    }
    CHECK(outer != nullptr);
    if (outer) CHECK(outer->object == cell1);

    const std::string empty = "@prefix ex: <http://ex/> . ex:empty ex:items () .";
    graph = parse_document(empty);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].object.kind, TermKind::Iri);
    CHECK_EQ(graph[0].object.value,
             "http://www.w3.org/1999/02/22-rdf-syntax-ns#nil");

    const std::string blank_item = "@prefix ex: <http://ex/> . ex:c ex:items ( [] ) .";
    graph = parse_document(blank_item);
    CHECK_EQ(graph.size(), 3u);
    const Triple* outer_blank = nullptr;
    const Triple* first_blank = nullptr;
    for (const Triple& triple : graph) {
        if (triple.predicate.value == "http://ex/items") outer_blank = &triple;
        if (triple.predicate.value ==
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#first") {
            first_blank = &triple;
        }
    }
    CHECK(outer_blank && first_blank);
    if (outer_blank && first_blank) {
        CHECK_EQ(outer_blank->object.kind, TermKind::Blank);
        CHECK_EQ(first_blank->subject.kind, TermKind::Blank);
        CHECK_EQ(first_blank->object.kind, TermKind::Blank);
        CHECK(outer_blank->object == first_blank->subject);
        CHECK(outer_blank->object.blank != first_blank->object.blank);
    }
}

const char* rich_document() {
    return R"TTL(
@prefix ex: <http://rich.example/ns/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@base <http://rich.example/base/> .

ex:s1 ex:p "hello"@en ; ex:n 42 ; ex:d 3.14 ; ex:b true ; ex:ref <rel/a> .
ex:list ex:items ( ex:a "x" 7 false ) .
[ ex:inside """multi
line""" ; ex:lang "Bonjour"@fr ] .
_:node ex:link _:node .
ex:dup ex:o ex:old .
@prefix ex: <http://rich.example/v2/> .
ex:s2 ex:p ex:new .
ex:q ex:multi "a", "b" ; ex:more <x>, <y> ; .
# trailing comment and whitespace

)TTL";
}

void test_chunk_equivalence_rich() {
    const std::string source = rich_document();
    std::vector<std::string> whole = parse_keys(source);
    CHECK(whole.size() > 20);

    const std::vector<std::vector<std::size_t>> plans = {
        {1}, {2}, {3}, {5}, {7}, {11}, {13}, {17}, {31}, {64}, {257},
        {1, 1, 2, 3, 5, 8, 13},
        {64, 1, 7, 3, 128},
    };
    for (const auto& plan : plans) {
        std::vector<std::string> chunked = chunk_keys_fixed(source, plan);
        if (chunked != whole) {
            ++g_failures;
            std::cerr << "chunk plan failed: " << plan[0] << " size=" << plan.size()
                      << " whole=" << whole.size() << " chunked=" << chunked.size() << '\n';
        }
        ++g_checks;
    }

    for (std::uint64_t seed = 1; seed <= 80; ++seed) {
        std::size_t max_chunk = 1 + static_cast<std::size_t>(seed % 96);
        std::vector<std::string> chunked = chunk_keys_random(source, seed, max_chunk);
        if (chunked != whole) {
            ++g_failures;
            std::cerr << "random chunk equivalence failed seed=" << seed
                      << " max=" << max_chunk << " counts=" << whole.size() << ','
                      << chunked.size() << '\n';
        }
        ++g_checks;
    }
}

void test_error_positions_chunk_equivalence() {
    struct Case {
        const char* name;
        std::string source;
        std::size_t expected_offset;
    };
    std::vector<Case> cases;

    const std::string decl = "@prefix ex: <http://ex/> . ";
    cases.push_back({"undefined-prefix",
                     "@prefix ex: <http://example.com/> . ex:a ex:p missing:o .",
                     std::string("@prefix ex: <http://example.com/> . ex:a ex:p ")
                             .size()});
    cases.back().expected_offset += 0;  // Points at 'm' in missing:o.

    cases.push_back({"unterminated-literal", decl + "ex:s ex:p \"abc",
                     decl.size() + std::string("ex:s ex:p ").size()});

    cases.push_back({"bad-escape", decl + "ex:s ex:p \"a\\q\" .",
                     decl.size() + std::string("ex:s ex:p \"a").size()});

    cases.push_back({"invalid-iri-space",
                     decl + "ex:s ex:p <http://example.com/a b> .",
                     decl.size() + std::string("ex:s ex:p <http://example.com/a").size()});

    cases.push_back({"missing-terminator", decl + "ex:s ex:p ex:o",
                     decl.size() + std::string("ex:s ex:p ex:o").size()});

    cases.push_back({"bad-second-statement",
                     decl + "ex:a ex:p ex:o .\nbad",
                     decl.size() + std::string("ex:a ex:p ex:o .\nbad").size()});

    cases.push_back(
        {"bad-number-dot-letter",
         "<http://www.w3.org/2013/TurtleTests/s> "
         "<http://www.w3.org/2013/TurtleTests/p> 123.abc .\n",
         85});

    const std::vector<std::vector<std::size_t>> plans = {
        {1}, {2}, {3}, {7}, {13}, {64}, {1, 4, 9, 17}
    };
    for (const Case& test_case : cases) {
        ErrorInfo whole = capture_whole_error(test_case.source);
        CHECK(whole.thrown);
        if (!whole.thrown) continue;
        CHECK_EQ(whole.offset, test_case.expected_offset);

        for (const auto& plan : plans) {
            ErrorInfo chunked = capture_chunk_error_fixed(test_case.source, plan);
            CHECK(chunked.thrown);
            if (chunked.thrown) {
                CHECK_EQ(chunked.offset, whole.offset);
                CHECK_EQ(chunked.line, whole.line);
                CHECK_EQ(chunked.column, whole.column);
            }
        }
        for (std::uint64_t seed = 1; seed <= 20; ++seed) {
            ErrorInfo chunked = capture_chunk_error_random(test_case.source, seed,
                                                          1 + seed % 37);
            CHECK(chunked.thrown);
            if (chunked.thrown) {
                CHECK_EQ(chunked.offset, whole.offset);
                CHECK_EQ(chunked.line, whole.line);
                CHECK_EQ(chunked.column, whole.column);
            }
        }
    }
}

void test_randomized_documents() {
    std::mt19937_64 rng(123456789);
    const std::vector<std::string> prefixes = {
        "ex", "ns", "a", "longprefix", "x"};
    for (int document = 0; document < 120; ++document) {
        std::ostringstream out;
        out << "@base <http://random.example/" << (document % 7) << "/> .\n";
        for (const std::string& prefix : prefixes) {
            out << "@prefix " << prefix << ": <http://" << prefix << ".example/ns/> .\n";
        }
        int statements = 1 + static_cast<int>(rng() % 12);
        for (int s = 0; s < statements; ++s) {
            std::string prefix = prefixes[rng() % prefixes.size()];
            out << prefix << ":s" << s << " " << prefix << ":p" << s << " ";
            int object_kind = static_cast<int>(rng() % 6);
            if (object_kind == 0) {
                out << prefix << ":o" << s;
            } else if (object_kind == 1) {
                out << "\"value " << s << " with spaces\"@"
                    << (rng() % 2 ? "en" : "fr");
            } else if (object_kind == 2) {
                out << "[" << prefix << ":inner " << prefix << ":v" << s
                    << " ; " << prefix << ":n " << (s % 100) << "]";
            } else if (object_kind == 3) {
                out << "(";
                int items = static_cast<int>(rng() % 5);
                for (int i = 0; i < items; ++i) {
                    if (i) out << ' ';
                    out << prefix << ":item" << i;
                }
                out << ")";
            } else if (object_kind == 4) {
                out << "_:b" << (s % 3);
            } else {
                out << "<relative/" << s << ">";
            }
            if (rng() % 2) {
                out << " ; " << prefix << ":q" << s << " " << prefix << ":q" << s;
            }
            out << " .\n";
        }
        std::string source = out.str();
        std::vector<std::string> whole = parse_keys(source);
        std::vector<std::string> bytewise = chunk_keys_fixed(source, {1});
        std::vector<std::string> random = chunk_keys_random(source, 9000 + document, 17);
        CHECK(bytewise == whole);
        CHECK(random == whole);
    }
}

void test_stream_callback_timing_and_state() {
    std::string first = "@prefix ex: <http://ex/> . ex:a ex:p ex:o .\n";
    StreamParser parser(Options{}, [](const Triple&) {});
    parser.feed(first);
    CHECK_EQ(parser.triple_count(), 1u);
    CHECK(parser.active_statement_bytes() <= 1u);
    CHECK(parser.peak_statement_bytes() >= 26u);  // The @prefix statement length.
    parser.finish();
    CHECK_EQ(parser.active_statement_bytes(), 0u);
    CHECK_EQ(parser.triple_count(), 1u);
}

void test_official_edge_regressions() {
    const std::string fragment_prefix =
        "@prefix : <http://example.org/base#> .\n"
        ":a :p :b .\n";
    std::vector<Triple> graph = parse_document(fragment_prefix);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].subject.value, "http://example.org/base#a");
    CHECK_EQ(graph[0].predicate.value, "http://example.org/base#p");
    CHECK_EQ(graph[0].object.value, "http://example.org/base#b");
    CHECK(chunk_keys_fixed(fragment_prefix, {1}) == parse_keys(fragment_prefix));
    CHECK(chunk_keys_random(fragment_prefix, 4242, 5) == parse_keys(fragment_prefix));

    const std::string sparql_style =
        "PREFIX ex: <http://example.org/sparql/>\n"
        "ex:a ex:p ex:o .\n";
    graph = parse_document(sparql_style);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].subject.value, "http://example.org/sparql/a");
    CHECK_EQ(graph[0].object.value, "http://example.org/sparql/o");
    CHECK(chunk_keys_fixed(sparql_style, {1, 2, 7}) == parse_keys(sparql_style));

    CHECK(parse_document("BASE <http://example.org/base/>", Options{}).empty());
    CHECK(parse_document("PreFIX : <http://example.org/empty/>", Options{}).empty());

    const std::string trailing_dash_local =
        "@prefix p: <http://a.example/> . p:s- <http://a.example/p> "
        "<http://a.example/o> .\n";
    graph = parse_document(trailing_dash_local);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].subject.value, "http://a.example/s-");

    const std::string consecutive_semis_and_comma =
        "@prefix ex: <http://ex/> .\n"
        "ex:s ex:p [ ex:q ex:o1\n"
        "          , ex:o2 ] ;; ex:r ex:o3 .\n";
    graph = parse_document(consecutive_semis_and_comma);
    CHECK_EQ(graph.size(), 4u);
    CHECK(chunk_keys_fixed(consecutive_semis_and_comma, {1}) ==
          parse_keys(consecutive_semis_and_comma));

    const std::string surrogate_pair =
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        "<x> rdfs:label \"\\ud801\\udc69\" .\n";
    graph = parse_document(surrogate_pair);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].object.kind, TermKind::Literal);
    CHECK_EQ(graph[0].object.value, "\xF0\x90\x91\xa9");

    Options base_options;
    base_options.base_iri = "https://example.test/base";
    graph = parse_document("<s> <p> 123.", base_options);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].object.value, "123");
    CHECK_EQ(graph[0].object.datatype, "http://www.w3.org/2001/XMLSchema#integer");

    graph = parse_document("<s> <p> 123.E+1 .", base_options);
    CHECK_EQ(graph.size(), 1u);
    CHECK_EQ(graph[0].object.value, "123.E+1");
    CHECK_EQ(graph[0].object.datatype, "http://www.w3.org/2001/XMLSchema#double");

    CHECK(throws_parse_error("@BASE <http://example.org/> .\n"));
    CHECK(throws_parse_error("@prefix <http://example.org/> .\n"));
    CHECK(throws_parse_error("_:abc:def <http://example/p> <http://example/o> .\n"));
    CHECK(throws_parse_error("@prefix : <http://example/> . :a~b :p :o .\n"));
    CHECK(throws_parse_error("@prefix : <http://example/> . :s :p :-o .\n"));
    CHECK(throws_parse_error("@prefix : <http://example/> . :s :p [ :p1 27. ] .\n"));
    CHECK(throws_parse_error("@prefix : <http://example/> . :x .\n"));
    CHECK(throws_parse_error("<http://example/\\u003C> <http://x/p> <http://x/o> .\n"));
    CHECK(throws_parse_error("BASE <http://example.org/> .\n<s> <p> <o> .\n"));
    CHECK(throws_parse_error("PREFIX invalid.: <http://example/i#>\n"
                             "valid:s valid:p invalid.:o .\n"));
}

}  // namespace

int main() {
    test_prefix_base_and_relative();
    test_duplicate_prefix_does_not_rewrite_committed();
    test_blank_identity();
    test_multiline_literals_and_language();
    test_collections();
    test_chunk_equivalence_rich();
    test_error_positions_chunk_equivalence();
    test_randomized_documents();
    test_stream_callback_timing_and_state();
    test_official_edge_regressions();

    std::cout << "Turtle stream tests: " << g_checks << " checks, " << g_failures
              << " failures\n";
    return g_failures == 0 ? 0 : 1;
}
