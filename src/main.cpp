// mhf — multiple-hypothesis exact Benjamini-Hochberg filter CLI.
//
// Usage:
//   mhf filter [options] SHARD_FILE...
//   mhf filter --shards-dir DIR [options]
//   mhf filter [options] < shard.csv          (stdin)
//   mhf bench --rows 10000000 --shards 8 --repeats 3
//
// Outputs the single final batch result after every shard has been merged.

#include "pipeline.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

using namespace mhf;

namespace {

constexpr const char* kVersion = "1.0.0";
constexpr double kRateGate = 5'000'000.0;

void print_usage(FILE* out) {
    std::fprintf(out,
        "mhf %s — exact Benjamini-Hochberg multiple-hypothesis filter\n\n"
        "Usage:\n"
        "  mhf filter [options] [SHARD_FILE ...]\n"
        "  mhf bench  [--rows N] [--shards K] [--repeats R]\n\n"
        "Filter options:\n"
        "  -q, --q DECIMAL          FDR budget (default 0.05)\n"
        "      --fdr DECIMAL        alias for --q\n"
        "      --id-column NAME     hypothesis id column (auto-detected)\n"
        "      --p-column NAME      p-value column (auto-detected)\n"
        "      --format FMT         auto|csv|tsv|jsonl|json (default auto)\n"
        "      --shards-dir DIR     read every regular file in DIR as a shard\n"
        "      --out-dir DIR        write summary.json + discoveries.csv +\n"
        "                           ranks.csv + quarantine.csv into DIR\n"
        "      --summary PATH       write summary JSON to PATH\n"
        "      --discoveries-csv P  write discovered rows CSV\n"
        "      --ranks-csv P        write every hypothesis rank CSV\n"
        "      --quarantine-csv P   write isolated missing/bad rows CSV\n"
        "      --no-records         omit per-record arrays from JSON output\n"
        "  -h, --help               show this help\n"
        "  -V, --version            print version\n\n"
        "Supported input: CSV/TSV with optional header (id,p or common aliases),\n"
        "JSONL objects ({\"id\":...,\"p\":...}) and JSON arrays. Missing markers\n"
        "(empty, NA, N/A, null, none, NaN, inf, ...) are quarantined. Duplicate\n"
        "ids are deduplicated exactly; shard/row order never changes the result.\n",
        kVersion);
}

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string csv_escape(const std::string& s) {
    if (s.find_first_of(",\"\n\r") == std::string::npos) return s;
    std::string out = "\"";
    for (char c : s) {
        if (c == '"') out += "\"\"";
        else out.push_back(c);
    }
    out.push_back('"');
    return out;
}

// Iterate tie groups of the canonical order and call fn(group_start_index,
// group_end_index_exclusive, midrank_1based).
template <class Fn>
void for_each_tie_group(const Result& r, Fn&& fn) {
    size_t i = 0;
    while (i < r.order.size()) {
        size_t j = i + 1;
        const CNum& base = r.recs[r.order[i]].p;
        while (j < r.order.size() && cmp_cnum(r.recs[r.order[j]].p, base) == 0) ++j;
        double midrank = (static_cast<double>(i + 1) + static_cast<double>(j)) / 2.0;
        fn(i, j, midrank);
        i = j;
    }
}

bool write_ranks_csv(const std::string& path, const Result& r, bool discovered_only,
                     std::string& error) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "cannot write " + path;
        return false;
    }
    out << "rank,midrank,id,p_exact,p_scientific,discovered\n";
    bool ok = true;
    for_each_tie_group(r, [&](size_t i, size_t j, double mid) {
        for (size_t p = i; p < j; ++p) {
            uint64_t rank = static_cast<uint64_t>(p + 1);
            bool discovered = rank <= r.k;
            if (discovered_only && !discovered) continue;
            const Rec& rec = r.recs[r.order[p]];
            char midbuf[32];
            std::snprintf(midbuf, sizeof(midbuf), "%.1f", mid);
            out << rank << ',' << midbuf << ',' << csv_escape(rec.id) << ','
                << cnum_plain(rec.p) << ',' << cnum_scientific(rec.p) << ','
                << (discovered ? "true" : "false") << '\n';
            if (!out) ok = false;
        }
    });
    out.close();
    if (!out || !ok) {
        error = "write failed: " + path;
        return false;
    }
    return true;
}

bool write_quarantine_csv(const std::string& path, const Result& r, std::string& error) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "cannot write " + path;
        return false;
    }
    out << "shard,line,id,raw,reason\n";
    for (const QuarItem& q : r.quarantine) {
        out << q.shard << ',' << q.line << ',' << csv_escape(q.id) << ','
            << csv_escape(q.raw) << ',' << csv_escape(q.reason) << '\n';
    }
    out.close();
    if (!out) {
        error = "write failed: " + path;
        return false;
    }
    return true;
}

std::string build_summary_json(const Result& r, bool include_records) {
    std::string out;
    out.reserve(4096);
    out += "{\n";
    out += "  \"schema\": \"mhf.filter.result/1\",\n";
    out += "  \"tool\": \"mhf\",\n";
    out += "  \"version\": \"" + std::string(kVersion) + "\",\n";
    out += "  \"q\": \"" + json_escape(r.q_text) + "\",\n";
    out += "  \"q_exact_scientific\": \"" + json_escape(decimal_scientific(r.qdec)) + "\",\n";
    out += "  \"counts\": {\n";
    out += "    \"input_rows\": " + std::to_string(r.input_rows) + ",\n";
    out += "    \"shard_count\": " + std::to_string(r.shard_count) + ",\n";
    out += "    \"quarantine_rows\": " + std::to_string(
             r.q_missing + r.q_nonfinite + r.q_out_of_range + r.q_unparsable + r.q_malformed) + ",\n";
    out += "    \"missing_rows\": " + std::to_string(r.q_missing) + ",\n";
    out += "    \"nonfinite_rows\": " + std::to_string(r.q_nonfinite) + ",\n";
    out += "    \"out_of_range_rows\": " + std::to_string(r.q_out_of_range) + ",\n";
    out += "    \"unparsable_rows\": " + std::to_string(r.q_unparsable) + ",\n";
    out += "    \"malformed_rows\": " + std::to_string(r.q_malformed) + ",\n";
    out += "    \"duplicate_rows_removed\": " + std::to_string(r.duplicate_rows) + ",\n";
    out += "    \"duplicate_id_conflicts\": " + std::to_string(r.duplicate_conflicts) + ",\n";
    out += "    \"valid_distinct_hypotheses\": " + std::to_string(r.m) + "\n";
    out += "  },\n";
    out += "  \"bh\": {\n";
    out += "    \"method\": \"benjamini-hochberg-step-up-exact-decimal\",\n";
    out += "    \"m\": " + std::to_string(r.m) + ",\n";
    out += "    \"k\": " + std::to_string(r.k) + ",\n";
    out += "    \"discovery_count\": " + std::to_string(r.k) + ",\n";
    out += "    \"boundary\": ";
    if (!r.boundary.has) {
        out += "null,\n";
    } else {
        out += "{\n";
        out += "      \"rank\": " + std::to_string(r.boundary.rank) + ",\n";
        out += "      \"p_exact\": \"" + json_escape(r.boundary.p_plain) + "\",\n";
        out += "      \"p_scientific\": \"" + json_escape(r.boundary.p_sci) + "\",\n";
        out += "      \"critical_fraction\": \"" + r.boundary.crit_num + "/" + r.boundary.crit_den + "\",\n";
        out += "      \"rule\": \"p_(k) <= q*k/m compared as exact decimal rationals\"\n";
        out += "    },\n";
    }
    out += "    \"elapsed_seconds\": " + std::to_string(r.elapsed_seconds) + "\n";
    out += "  },\n";
    out += "  \"fingerprint\": \"" + r.fingerprint + "\"";

    if (include_records) {
        out += ",\n  \"discoveries\": [\n";
        bool first = true;
        for_each_tie_group(r, [&](size_t gi, size_t gj, double mid) {
            for (size_t p = gi; p < gj; ++p) {
                uint64_t rank = static_cast<uint64_t>(p + 1);
                if (rank > r.k) continue;
                const Rec& rec = r.recs[r.order[p]];
                char midbuf[32];
                std::snprintf(midbuf, sizeof(midbuf), "%.1f", mid);
                if (!first) out += ",\n";
                first = false;
                out += "    {\"rank\": " + std::to_string(rank) + ", \"midrank\": " + midbuf +
                     ", \"id\": \"" + json_escape(rec.id) + "\", \"p_exact\": \"" +
                     json_escape(cnum_plain(rec.p)) + "\", \"p_scientific\": \"" +
                     json_escape(cnum_scientific(rec.p)) + "\"}";
            }
        });
        out += "\n  ],\n  \"quarantine\": [\n";
        for (size_t i = 0; i < r.quarantine.size(); ++i) {
            const QuarItem& q = r.quarantine[i];
            if (i) out += ",\n";
            out += "    {\"shard\": " + std::to_string(q.shard) + ", \"line\": " + std::to_string(q.line) +
                 ", \"id\": \"" + json_escape(q.id) + "\", \"raw\": \"" + json_escape(q.raw) +
                 "\", \"reason\": \"" + json_escape(q.reason) + "\"}";
        }
        out += "\n  ]\n";
    } else {
        out += "\n";
    }
    out += "}\n";
    return out;
}

int run_filter(int argc, char** argv, int arg0) {
    Options opt;
    bool include_records = true;
    for (int i = arg0; i < argc; ++i) {
        std::string a = argv[i];
        auto need_value = [&](const std::string& flag) -> std::string {
            if (i + 1 >= argc) {
                std::fprintf(stderr, "mhf: option %s requires a value\n", flag.c_str());
                print_usage(stderr);
                std::exit(2);
            }
            return std::string(argv[++i]);
        };
        if (a == "-h" || a == "--help") {
            print_usage(stdout);
            return 0;
        }
        if (a == "-V" || a == "--version") {
            std::printf("mhf %s\n", kVersion);
            return 0;
        }
        if (a == "-q" || a == "--q" || a == "--fdr" || a == "--alpha" || a == "--budget") {
            opt.q_text = need_value(a);
        } else if (a.rfind("--q=", 0) == 0) {
            opt.q_text = a.substr(4);
        } else if (a == "--id-column") {
            opt.id_column = need_value(a);
        } else if (a.rfind("--id-column=", 0) == 0) {
            opt.id_column = a.substr(12);
        } else if (a == "--p-column") {
            opt.p_column = need_value(a);
        } else if (a.rfind("--p-column=", 0) == 0) {
            opt.p_column = a.substr(11);
        } else if (a == "--format") {
            opt.format = need_value(a);
        } else if (a.rfind("--format=", 0) == 0) {
            opt.format = a.substr(9);
        } else if (a == "--shards-dir") {
            opt.shards_dir = need_value(a);
        } else if (a.rfind("--shards-dir=", 0) == 0) {
            opt.shards_dir = a.substr(13);
        } else if (a == "--out-dir") {
            opt.out_dir = need_value(a);
        } else if (a.rfind("--out-dir=", 0) == 0) {
            opt.out_dir = a.substr(10);
        } else if (a == "--summary") {
            opt.summary_path = need_value(a);
        } else if (a.rfind("--summary=", 0) == 0) {
            opt.summary_path = a.substr(10);
        } else if (a == "--discoveries-csv") {
            opt.discoveries_csv = need_value(a);
        } else if (a.rfind("--discoveries-csv=", 0) == 0) {
            opt.discoveries_csv = a.substr(18);
        } else if (a == "--ranks-csv") {
            opt.ranks_csv = need_value(a);
        } else if (a.rfind("--ranks-csv=", 0) == 0) {
            opt.ranks_csv = a.substr(12);
        } else if (a == "--quarantine-csv") {
            opt.quarantine_csv = need_value(a);
        } else if (a.rfind("--quarantine-csv=", 0) == 0) {
            opt.quarantine_csv = a.substr(17);
        } else if (a == "--no-records") {
            include_records = false;
        } else if (a == "--threads") {
            opt.threads = std::atoi(need_value(a).c_str());
        } else if (a.rfind("--threads=", 0) == 0) {
            opt.threads = std::atoi(a.substr(11).c_str());
        } else if (!a.empty() && a[0] == '-') {
            std::fprintf(stderr, "mhf: unknown option %s\n\n", a.c_str());
            print_usage(stderr);
            return 2;
        } else {
            opt.files.push_back(a);
        }
    }

    if (!opt.out_dir.empty()) {
        std::string err;
        if (!ensure_dir(opt.out_dir, err)) {
            std::fprintf(stderr, "mhf: %s\n", err.c_str());
            return 1;
        }
        if (opt.summary_path.empty()) opt.summary_path = opt.out_dir + "/summary.json";
        if (opt.discoveries_csv.empty()) opt.discoveries_csv = opt.out_dir + "/discoveries.csv";
        if (opt.ranks_csv.empty()) opt.ranks_csv = opt.out_dir + "/ranks.csv";
        if (opt.quarantine_csv.empty()) opt.quarantine_csv = opt.out_dir + "/quarantine.csv";
    }

    std::vector<Source> sources;
    std::string error;
    if (!gather_sources(opt, sources, error)) {
        std::fprintf(stderr, "mhf: %s\n", error.c_str());
        return 1;
    }

    Result result;
    if (!process_pipeline(opt, sources, result, error)) {
        std::fprintf(stderr, "mhf: %s\n", error.c_str());
        return 1;
    }

    if (!opt.ranks_csv.empty()) {
        if (!write_ranks_csv(opt.ranks_csv, result, false, error)) {
            std::fprintf(stderr, "mhf: %s\n", error.c_str());
            return 1;
        }
    }
    if (!opt.discoveries_csv.empty()) {
        if (!write_ranks_csv(opt.discoveries_csv, result, true, error)) {
            std::fprintf(stderr, "mhf: %s\n", error.c_str());
            return 1;
        }
    }
    if (!opt.quarantine_csv.empty()) {
        if (!write_quarantine_csv(opt.quarantine_csv, result, error)) {
            std::fprintf(stderr, "mhf: %s\n", error.c_str());
            return 1;
        }
    }

    std::string json = build_summary_json(result, include_records);
    if (!opt.summary_path.empty()) {
        if (!atomic_write_text(opt.summary_path, json, error)) {
            std::fprintf(stderr, "mhf: %s\n", error.c_str());
            return 1;
        }
    }
    std::fwrite(json.data(), 1, json.size(), stdout);
    if (!json.empty() && json.back() != '\n') std::putchar('\n');
    return 0;
}

// Deterministic xorshift64* generator for the in-memory benchmark.
struct Rng {
    uint64_t state = 0x123456789abcdef0ULL;
    uint64_t next() {
        uint64_t x = state;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        state = x;
        return x * 0x2545F4914F6CDD1DULL;
    }
    double uniform() { return static_cast<double>(next() >> 11) * (1.0 / 9007199254740992.0); }
};

std::vector<Source> build_bench_sources(uint64_t rows, uint32_t shards) {
    std::vector<Source> sources(shards);
    std::vector<std::string> buffers(shards);
    uint64_t per = rows / shards;
    uint64_t extra = rows % shards;
    uint64_t global = 0;
    Rng rng;
    char line[160];
    for (uint32_t s = 0; s < shards; ++s) {
        uint64_t n = per + (s < extra ? 1 : 0);
        std::string& buf = buffers[s];
        buf.reserve(static_cast<size_t>(n) * 42 + 32);
        buf += "id,p\n";
        for (uint64_t k = 0; k < n; ++k, ++global) {
            double p;
            uint64_t roll = rng.next() % 1000;
            if (roll < 6) {
                int exp = static_cast<int>(rng.next() % 300) + 1;
                p = std::pow(10.0, -static_cast<double>(exp)) * (1.0 + rng.uniform() * 9.0);
            } else if (roll < 20) {
                p = rng.uniform() * 0.01;
            } else {
                p = rng.uniform();
            }
            int len = std::snprintf(line, sizeof(line), "H%09llu,%.17g\n",
                                    static_cast<unsigned long long>(global), p);
            buf.append(line, static_cast<size_t>(len));
        }
        sources[s].name = "bench-shard-" + std::to_string(s) + ".csv";
        sources[s].data = std::move(buf);
    }
    return sources;
}

int run_bench(int argc, char** argv, int arg0) {
    uint64_t rows = 10'000'000;
    uint32_t shards = 8;
    int repeats = 3;
    int threads = 0;
    for (int i = arg0; i < argc; ++i) {
        std::string a = argv[i];
        auto need = [&](const std::string& f) -> std::string {
            if (i + 1 >= argc) { std::fprintf(stderr, "mhf bench: %s requires value\n", f.c_str()); return ""; }
            return std::string(argv[++i]);
        };
        if (a == "--rows") rows = std::strtoull(need(a).c_str(), nullptr, 10);
        else if (a.rfind("--rows=", 0) == 0) rows = std::strtoull(a.substr(7).c_str(), nullptr, 10);
        else if (a == "--shards") shards = static_cast<uint32_t>(std::stoul(need(a)));
        else if (a.rfind("--shards=", 0) == 0) shards = static_cast<uint32_t>(std::stoul(a.substr(9)));
        else if (a == "--repeats") repeats = std::atoi(need(a).c_str());
        else if (a.rfind("--repeats=", 0) == 0) repeats = std::atoi(a.substr(10).c_str());
        else if (a == "--threads") threads = std::atoi(need(a).c_str());
        else if (a.rfind("--threads=", 0) == 0) threads = std::atoi(a.substr(11).c_str());
        else if (a == "--json") { /* default output is JSON */ }
        else if (a == "-h" || a == "--help") {
            std::printf("mhf bench [--rows N] [--shards K] [--repeats R] [--threads T]\n");
            return 0;
        } else {
            std::fprintf(stderr, "mhf bench: unknown option %s\n", a.c_str());
            return 2;
        }
    }
    if (repeats < 1) repeats = 1;
    if (shards == 0) shards = 1;

    std::vector<Source> sources = build_bench_sources(rows, shards);
    Options opt;
    opt.q_text = "0.05";
    opt.threads = threads;
    opt.compute_fingerprint = false;  // bench times the filter hot path only

    // Warm-up (allocator, cache, branch prediction) — not counted.
    {
        Result warm;
        std::string err;
        if (!process_pipeline(opt, sources, warm, err)) {
            std::fprintf(stderr, "mhf bench warmup failed: %s\n", err.c_str());
            return 1;
        }
    }

    std::vector<double> seconds;
    std::vector<double> rates;
    uint64_t last_k = 0, last_m = 0;
    int last_threads = 1;
    for (int r = 0; r < repeats; ++r) {
        Result res;
        std::string err;
        auto t0 = std::chrono::steady_clock::now();
        if (!process_pipeline(opt, sources, res, err)) {
            std::fprintf(stderr, "mhf bench run %d failed: %s\n", r + 1, err.c_str());
            return 1;
        }
        auto t1 = std::chrono::steady_clock::now();
        double secs = std::chrono::duration<double>(t1 - t0).count();
        // process_sources already times the same region; use the outer clock
        // which also covers result setup (identical work).
        (void)res.elapsed_seconds;
        seconds.push_back(secs);
        rates.push_back(static_cast<double>(rows) / secs);
        last_k = res.k;
        last_m = res.m;
        last_threads = res.threads_used;
    }
    std::vector<double> sorted_rates = rates;
    std::sort(sorted_rates.begin(), sorted_rates.end());
    double median_rate = sorted_rates[sorted_rates.size() / 2];
    bool pass = median_rate >= kRateGate;

    std::printf("{\n");
    std::printf("  \"tool\": \"mhf\",\n  \"mode\": \"bench\",\n");
    std::printf("  \"version\": \"%s\",\n", kVersion);
    std::printf("  \"rows\": %llu,\n", static_cast<unsigned long long>(rows));
    std::printf("  \"shards\": %u,\n", shards);
    std::printf("  \"repeats\": %d,\n", repeats);
    std::printf("  \"threads\": %d,\n", last_threads);
    std::printf("  \"seconds\": [");
    for (size_t i = 0; i < seconds.size(); ++i)
        std::printf("%s%.6f", i ? ", " : "", seconds[i]);
    std::printf("],\n");
    std::printf("  \"rates_per_sec\": [");
    for (size_t i = 0; i < rates.size(); ++i)
        std::printf("%s%.0f", i ? ", " : "", rates[i]);
    std::printf("],\n");
    std::printf("  \"median_rate_per_sec\": %.0f,\n", median_rate);
    std::printf("  \"rate_gate_per_sec\": %.0f,\n", kRateGate);
    std::printf("  \"m\": %llu,\n  \"k\": %llu,\n",
                static_cast<unsigned long long>(last_m),
                static_cast<unsigned long long>(last_k));
    std::printf("  \"pass\": %s\n}\n", pass ? "true" : "false");
    return pass ? 0 : 3;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc >= 2) {
        std::string first = argv[1];
        if (first == "bench") return run_bench(argc, argv, 2);
        if (first == "filter") return run_filter(argc, argv, 2);
        if (first == "-h" || first == "--help") {
            print_usage(stdout);
            return 0;
        }
        if (first == "-V" || first == "--version") {
            std::printf("mhf %s\n", kVersion);
            return 0;
        }
    }
    return run_filter(argc, argv, 1);
}
