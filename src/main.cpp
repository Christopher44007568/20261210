#include "turtle_stream/turtle.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>

namespace {

void print_usage(std::ostream& out) {
    out << "Usage: turtle-stream [options] [input.ttl]\n"
           "Convert Turtle/RDF source to N-Triples on stdout.\n\n"
           "Options:\n"
           "  --base <IRI>     Base IRI for relative references (default: file URI of input)\n"
           "  --chunk <bytes>  Input chunk size (default: 65536)\n"
           "  --help           Show this help\n";
}

std::string file_uri(const std::string& path) {
    std::error_code ec;
    std::filesystem::path absolute = std::filesystem::absolute(path, ec);
    if (ec) absolute = std::filesystem::path(path);
    return "file://" + absolute.lexically_normal().string();
}

class NTriplesWriter {
public:
    explicit NTriplesWriter(std::ostream& output) : output_(output) {
        buffer_.reserve(1 << 20);
    }

    void write(const turtle_stream::Triple& triple) {
        turtle_stream::append_triple_ntriples(buffer_, triple);
        if (buffer_.size() >= (1u << 20)) flush();
    }

    void flush() {
        if (!buffer_.empty()) {
            output_.write(buffer_.data(),
                          static_cast<std::streamsize>(buffer_.size()));
            buffer_.clear();
        }
    }

private:
    std::ostream& output_;
    std::string buffer_;
};

int run_stream(std::istream& input, const turtle_stream::Options& options,
                std::size_t chunk_size) {
    NTriplesWriter writer(std::cout);
    turtle_stream::StreamParser parser(
        options, [&](const turtle_stream::Triple& triple) { writer.write(triple); });
    std::string buffer;
    buffer.resize(chunk_size);
    while (input) {
        input.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        std::streamsize count = input.gcount();
        if (count > 0) {
            parser.feed(std::string_view(buffer.data(), static_cast<std::size_t>(count)));
        }
        if (input.eof()) break;
    }
    parser.finish();
    writer.flush();
    std::cout.flush();
    std::cerr << "triples=" << parser.triple_count()
              << " bytes=" << parser.bytes_seen()
              << " peak_statement_bytes=" << parser.peak_statement_bytes() << '\n';
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    std::string input_path;
    std::string base_iri;
    std::size_t chunk_size = 65536;
    bool have_base = false;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--help" || arg == "-h") {
            print_usage(std::cout);
            return 0;
        }
        if (arg == "--base") {
            if (++i >= argc) {
                std::cerr << "error: --base requires an IRI\n";
                return 2;
            }
            base_iri = argv[i];
            have_base = true;
        } else if (arg.rfind("--base=", 0) == 0) {
            base_iri = arg.substr(7);
            have_base = true;
        } else if (arg == "--chunk") {
            if (++i >= argc) {
                std::cerr << "error: --chunk requires a size\n";
                return 2;
            }
            chunk_size = static_cast<std::size_t>(std::strtoull(argv[i], nullptr, 10));
            if (chunk_size == 0) chunk_size = 65536;
        } else if (arg.rfind("--chunk=", 0) == 0) {
            chunk_size = static_cast<std::size_t>(std::strtoull(arg.substr(8).c_str(), nullptr, 10));
            if (chunk_size == 0) chunk_size = 65536;
        } else if (arg == "-") {
            input_path.clear();
        } else if (arg.rfind('-', 0) == 0) {
            std::cerr << "error: unknown option " << arg << '\n';
            print_usage(std::cerr);
            return 2;
        } else if (input_path.empty()) {
            input_path = arg;
        } else {
            std::cerr << "error: unexpected argument " << arg << '\n';
            return 2;
        }
    }

    turtle_stream::Options options;
    if (have_base) {
        options.base_iri = base_iri;
    } else if (!input_path.empty()) {
        options.base_iri = file_uri(input_path);
    }

    try {
        if (input_path.empty()) {
            std::ios::sync_with_stdio(false);
            return run_stream(std::cin, options, chunk_size);
        }
        std::ifstream file(input_path, std::ios::binary);
        if (!file) {
            std::cerr << "error: cannot open " << input_path << '\n';
            return 2;
        }
        std::ios::sync_with_stdio(false);
        return run_stream(file, options, chunk_size);
    } catch (const turtle_stream::ParseError& error) {
        std::cerr << "Turtle parse error at byte " << error.offset << " (line "
                  << error.line << ", column " << error.column << "): "
                  << error.what() << '\n';
        return 1;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << '\n';
        return 1;
    }
}
