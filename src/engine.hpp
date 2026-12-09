#pragma once

// Batch multiple-hypothesis filter engine.
//
// Semantics (the canonical whole-batch Benjamini-Hochberg step-up filter):
//   * every input file is one shard; shards may arrive in any order and may
//     overlap or repeat records;
//   * rows whose p-value is missing/non-finite/out-of-range/unparsable are
//     explicitly quarantined and never enter the testing multiplicity m;
//   * valid rows are deduplicated by hypothesis id: repeated deliveries of
//     the same hypothesis count once, so duplicate amplification cannot
//     change m, k or the discovery set;
//   * the remaining m exact decimal p-values are ordered by (p exact, id),
//     and k = max { i : p_(i) <= q*i/m } is decided with exact rational
//     cross multiplication (a conservative double screen only skips ranks
//     whose margin is orders of magnitude above floating-point error);
//   * discoveries are the first k canonical ranks; the max-index rule never
//     cuts a tie group at the boundary.
//
// The engine is batch-only: all shards are merged before the single final
// result is published.  Memory is O(number of distinct pending hypotheses
// plus quarantined rows); there is no per-shard or O(rows^2) state.

#include "bigint.hpp"
#include "cnum.hpp"
#include "json_min.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <string>
#include <string_view>
#include <sys/stat.h>
#include <vector>

namespace mhf {

inline constexpr uint32_t EMPTY_SLOT = std::numeric_limits<uint32_t>::max();

struct Options {
    std::string q_text = "0.05";
    std::string id_column;
    std::string p_column;
    std::string format = "auto";  // auto | csv | tsv | jsonl | json
    std::vector<std::string> files;
    std::string shards_dir;
    std::string out_dir;
    std::string summary_path;
    std::string discoveries_csv;
    std::string ranks_csv;
    std::string quarantine_csv;
    int threads = 0;  // 0 = hardware concurrency (shard-level parallelism)
    bool compute_fingerprint = true;
};

struct Source {
    std::string name;
    std::string data;
};

struct QuarItem {
    std::string id;
    std::string raw;
    std::string reason;
    int shard = 0;
    long long line = 0;
};

struct Rec {
    std::string id;
    CNum p;
    uint64_t id_hash = 0;
};

struct Boundary {
    bool has = false;
    uint64_t rank = 0;
    CNum pnum;
    std::string p_plain;
    std::string p_sci;
    std::string crit_num = "0";
    std::string crit_den = "1";
};

struct Result {
    std::string q_text;
    Decimal qdec;
    double qapprox = 0.0;

    uint64_t input_rows = 0;
    uint64_t shard_count = 0;
    uint64_t q_missing = 0;
    uint64_t q_nonfinite = 0;
    uint64_t q_out_of_range = 0;
    uint64_t q_unparsable = 0;
    uint64_t q_malformed = 0;
    uint64_t duplicate_rows = 0;
    uint64_t duplicate_conflicts = 0;

    uint64_t m = 0;
    uint64_t k = 0;

    std::vector<Rec> recs;
    std::vector<uint32_t> order;
    std::vector<QuarItem> quarantine;

    Boundary boundary;
    std::string fingerprint;
    double elapsed_seconds = 0.0;
    double stage_parse = 0.0;
    double stage_sort = 0.0;
    double stage_bh = 0.0;
    double stage_fp = 0.0;
    double stage_merge = 0.0;
    int threads_used = 1;
};

inline uint64_t fnv1a64(const std::string& s) {
    uint64_t h = 1469598103934665603ULL;
    for (unsigned char c : s) {
        h ^= static_cast<uint64_t>(c);
        h *= 1099511628211ULL;
    }
    return h;
}

inline std::string normalize_header(std::string_view s) {
    std::string out;
    out.reserve(s.size());
    for (char c : s) {
        if (c == '_' || c == '-' || c == '.' || c == ' ') continue;
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c + ('a' - 'A'));
        out.push_back(c);
    }
    return out;
}

inline const std::vector<std::string>& id_aliases() {
    static const std::vector<std::string> v = {
        "id", "hypothesisid", "hypothesis", "hid", "uid", "userid", "name",
        "key", "feature", "probe", "gene", "variant", "recordid", "rowid",
        "itemid", "hyp", "identifier"};
    return v;
}

inline const std::vector<std::string>& p_aliases() {
    static const std::vector<std::string> v = {
        "p", "pvalue", "pvalues", "pval", "prob"};
    return v;
}

inline bool is_alias(const std::string& norm, const std::vector<std::string>& aliases) {
    for (const auto& a : aliases) {
        if (norm == a) return true;
    }
    return false;
}

inline std::string read_file_text(const std::string& path, std::string& error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        error = "cannot open input file: " + path;
        return {};
    }
    std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (in.bad()) {
        error = "failed reading input file: " + path;
        return {};
    }
    return data;
}

inline std::vector<std::string> list_shard_files(const std::string& dir, std::string& error) {
    std::vector<std::string> out;
    DIR* d = opendir(dir.c_str());
    if (!d) {
        error = "cannot open shards directory: " + dir;
        return out;
    }
    struct dirent* e;
    while ((e = readdir(d)) != nullptr) {
        if (e->d_name[0] == '.') continue;
        std::string full = dir + "/" + e->d_name;
        struct stat st;
        if (stat(full.c_str(), &st) != 0) continue;
        if (S_ISREG(st.st_mode)) out.push_back(full);
    }
    closedir(d);
    std::sort(out.begin(), out.end());
    return out;
}

inline std::string_view trim_view(std::string_view s) {
    size_t b = 0;
    size_t e = s.size();
    while (b < e && (s[b] == ' ' || s[b] == '\t' || s[b] == '\r' || s[b] == '\n')) ++b;
    while (e > b && (s[e - 1] == ' ' || s[e - 1] == '\t' || s[e - 1] == '\r' || s[e - 1] == '\n')) --e;
    return s.substr(b, e - b);
}

// Split one physical line into field views.  Supports double-quoted fields;
// returned views point into the caller-owned line buffer.
inline void split_csv_line(std::string_view line, char delim,
                           std::vector<std::string_view>& fields) {
    fields.clear();
    size_t n = line.size();
    size_t i = 0;
    while (true) {
        while (i < n && (line[i] == ' ' || line[i] == '\t')) ++i;
        size_t start = i;
        if (i < n && line[i] == '"') {
            ++i;
            start = i;
            while (i < n) {
                if (line[i] == '"') {
                    if (i + 1 < n && line[i + 1] == '"') {
                        i += 2;
                        continue;
                    }
                    break;
                }
                ++i;
            }
            std::string_view field = line.substr(start, i - start);
            fields.push_back(field);
            if (i < n && line[i] == '"') ++i;
            while (i < n && (line[i] == ' ' || line[i] == '\t')) ++i;
            if (i < n && line[i] == delim) {
                ++i;
                continue;
            }
            break;
        }
        while (i < n && line[i] != delim) ++i;
        std::string_view field = line.substr(start, i - start);
        while (!field.empty() && (field.front() == ' ' || field.front() == '\t')) field.remove_prefix(1);
        while (!field.empty() && (field.back() == ' ' || field.back() == '\t' ||
                                  field.back() == '\r')) field.remove_suffix(1);
        fields.push_back(field);
        if (i < n && line[i] == delim) {
            ++i;
            continue;
        }
        break;
    }
}

struct IdTable {
    static constexpr uint32_t EMPTY = std::numeric_limits<uint32_t>::max();
    std::vector<uint32_t> slot;
    std::vector<uint64_t> hashv;
    size_t mask = 0;
    uint64_t used = 0;

    IdTable(size_t capacity = 1 << 16) { init(capacity); }

    void init(size_t cap) {
        size_t c = 1;
        while (c < cap) c <<= 1;
        slot.assign(c, EMPTY);
        hashv.assign(c, 0);
        mask = c - 1;
        used = 0;
    }

    void rehash(size_t new_cap) {
        std::vector<uint32_t> old_slot;
        std::vector<uint64_t> old_hash;
        old_slot.swap(slot);
        old_hash.swap(hashv);
        init(new_cap);
        for (size_t i = 0; i < old_slot.size(); ++i) {
            if (old_slot[i] == EMPTY) continue;
            insert_raw(old_slot[i], old_hash[i]);
        }
    }

    void insert_raw(uint32_t rec, uint64_t h) {
        size_t pos = static_cast<size_t>(h) & mask;
        while (slot[pos] != EMPTY) pos = (pos + 1) & mask;
        slot[pos] = rec;
        hashv[pos] = h;
        ++used;
    }

    void maybe_grow() {
        if (used * 10 >= (mask + 1) * 7) rehash((mask + 1) * 2);
    }

    void insert(uint32_t rec, uint64_t h) {
        maybe_grow();
        insert_raw(rec, h);
    }
};

inline bool bh_le_exact(const Decimal& p, const Decimal& q, uint64_t i, uint64_t m,
                        const Pow10Table& p10) {
    long long e = std::min(static_cast<long long>(p.exp), static_cast<long long>(q.exp));
    long long ap = static_cast<long long>(p.exp) - e;
    long long aq = static_cast<long long>(q.exp) - e;

    BigUInt left(p.digits);
    left.mul_small(m);
    if (ap > 0) {
        if (static_cast<size_t>(ap) < p10.pow10.size()) left.mul(p10.pow10[static_cast<size_t>(ap)]);
        else for (long long k = 0; k < ap; ++k) left.mul_small(10);
    }

    BigUInt right(q.digits);
    right.mul_small(i);
    if (aq > 0) {
        if (static_cast<size_t>(aq) < p10.pow10.size()) right.mul(p10.pow10[static_cast<size_t>(aq)]);
        else for (long long k = 0; k < aq; ++k) right.mul_small(10);
    }
    return BigUInt::compare(left, right) <= 0;
}

// Fast conservative screen.  The double arithmetic carries a relative error
// below a few 1e-15; the 1e-12 margin is >1000x larger, so any rank inside
// the margin is decided by the exact integer test instead.
inline bool bh_le_cnum(const CNum& p, const Decimal& q, double q_approx,
                       uint64_t i, uint64_t m, const Pow10Table& p10) {
    double threshold = q_approx * static_cast<double>(i) / static_cast<double>(m);
    double gap = p.approx - threshold;
    double scale = std::max(std::fabs(p.approx), std::fabs(threshold));
    if (std::fabs(gap) > 1e-12 * std::max(scale, 1e-300)) {
        return gap < 0.0;
    }
    return bh_le_exact(cnum_to_decimal(p), q, i, m, p10);
}

inline void add_quarantine(Result& res, int shard, long long line,
                           std::string id, std::string raw, const std::string& reason) {
    QuarItem item;
    item.id = std::move(id);
    item.raw = std::move(raw);
    item.reason = reason;
    item.shard = shard;
    item.line = line;
    res.quarantine.push_back(std::move(item));
    if (reason.rfind("missing", 0) == 0) ++res.q_missing;
    else if (reason == "nonfinite" || reason == "nan" || reason == "infinity") ++res.q_nonfinite;
    else if (reason == "out_of_range") ++res.q_out_of_range;
    else if (reason.rfind("unparsable", 0) == 0 || reason == "bad_exponent") ++res.q_unparsable;
    else ++res.q_malformed;
}

// Exact canonical ordering of all records.  A stable LSD radix sort on the
// order-preserving bits of the binary64 screen value gives O(n) coarse
// order; correctly-rounded strtod is monotone, so distinct exact decimals
// never cross buckets.  Within every equal-bits bucket the exact decimal
// comparator (plus id tie-break) produces the definitive order; buckets are
// singleton except for deliberately collapsed values (sub-ULP or underflowed
// tiny p-values), which the exact path resolves.
inline void radix_sort_canonical(Result& res) {
    const size_t n = res.recs.size();
    res.order.resize(n);
    for (uint32_t i = 0; i < static_cast<uint32_t>(n); ++i) res.order[i] = i;
    if (n < 2) return;

    struct REntry {
        uint64_t key;
        uint32_t rec;
    };
    std::vector<REntry> src(n), dst(n);
    for (uint32_t i = 0; i < static_cast<uint32_t>(n); ++i) {
        src[i].key = res.recs[i].p.dkey;
        src[i].rec = i;
    }

    std::vector<size_t> count(1 << 16), pos(1 << 16);
    for (int shift = 0; shift < 64; shift += 16) {
        std::fill(count.begin(), count.end(), size_t{0});
        for (const REntry& e : src) ++count[(e.key >> shift) & 0xFFFFu];
        size_t sum = 0;
        for (int b = 0; b < (1 << 16); ++b) {
            pos[b] = sum;
            sum += count[b];
        }
        for (const REntry& e : src) {
            size_t b = (e.key >> shift) & 0xFFFFu;
            dst[pos[b]++] = e;
        }
        src.swap(dst);
    }

    auto entry_exact_cmp = [&](const REntry& ea, const REntry& eb) {
        const Rec& x = res.recs[ea.rec];
        const Rec& y = res.recs[eb.rec];
        int c = cmp_cnum(x.p, y.p);
        if (c != 0) return c < 0;
        return x.id < y.id;
    };

    size_t l = 0;
    while (l < n) {
        uint64_t key_l = src[l].key;
        size_t r = l + 1;
        while (r < n && src[r].key == key_l) ++r;
        if (r - l > 1) {
            std::sort(src.begin() + static_cast<std::ptrdiff_t>(l),
                      src.begin() + static_cast<std::ptrdiff_t>(r), entry_exact_cmp);
        }
        l = r;
    }

    for (size_t i = 0; i < n; ++i) res.order[i] = src[i].rec;
}

inline bool gather_sources(Options& opt, std::vector<Source>& sources, std::string& error) {
    if (!opt.shards_dir.empty()) {
        std::vector<std::string> files = list_shard_files(opt.shards_dir, error);
        if (!error.empty()) return false;
        for (const auto& f : files) opt.files.push_back(f);  // opt is const-ish; caller passes mutable
    }
    for (const auto& path : opt.files) {
        Source s;
        s.name = path;
        s.data = read_file_text(path, error);
        if (!error.empty()) return false;
        sources.push_back(std::move(s));
    }
    if (sources.empty()) {
        Source s;
        s.name = "<stdin>";
        std::string data((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>());
        if (!std::cin.good() && !std::cin.eof()) {
            error = "failed reading stdin";
            return false;
        }
        s.data = std::move(data);
        sources.push_back(std::move(s));
    }
    return true;
}

// Atomic text write: temp file in the same directory then rename.
inline bool atomic_write_text(const std::string& path, const std::string& content, std::string& error) {
    std::string tmp = path + ".tmp." + std::to_string(static_cast<unsigned long long>(
        std::chrono::steady_clock::now().time_since_epoch().count()));
    std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "cannot write " + tmp;
        return false;
    }
    out.write(content.data(), static_cast<std::streamsize>(content.size()));
    out.close();
    if (!out) {
        error = "write failed: " + tmp;
        std::remove(tmp.c_str());
        return false;
    }
    if (std::rename(tmp.c_str(), path.c_str()) != 0) {
        error = "atomic rename failed: " + tmp + " -> " + path;
        std::remove(tmp.c_str());
        return false;
    }
    return true;
}

inline bool ensure_dir(const std::string& dir, std::string& error) {
    if (dir.empty()) return true;
    struct stat st;
    if (stat(dir.c_str(), &st) == 0) return S_ISDIR(st.st_mode);
    if (mkdir(dir.c_str(), 0755) == 0) return true;
    // Try one level of parents.
    size_t slash = dir.find_last_of('/');
    if (slash != std::string::npos && slash > 0) {
        if (!ensure_dir(dir.substr(0, slash), error)) return false;
        if (mkdir(dir.c_str(), 0755) == 0) return true;
    }
    error = "cannot create output directory: " + dir;
    return false;
}

}  // namespace mhf
