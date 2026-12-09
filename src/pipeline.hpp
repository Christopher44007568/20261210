#pragma once

// Parallel shard pipeline:
//   1. every shard is parsed independently (the expensive text/number work)
//      by a small worker pool; each shard produces its own valid records and
//      an explicit quarantine list;
//   2. a single deterministic merge pass deduplicates records by hypothesis
//      id with the open-addressing table and accumulates counts/quarantine
//      in shard order;
//   3. exact canonical radix order, exact BH step-up and the fingerprint run
//      on the merged batch.
//
// Thread scheduling never affects the result: shards are independent and the
// merge order is fixed by shard index.  Memory is O(number of pending
// hypotheses + quarantined rows) with a bounded worker count.

#include "engine.hpp"

#include <atomic>
#include <thread>

namespace mhf {

// JSON object keys are matched case/separator-insensitively against the
// normalized alias lists (e.g. "p_value" / "P-Value" -> "pvalue").
inline const JVal* find_json_field(const JVal& obj,
                                   const std::vector<std::string>& aliases) {
    if (obj.type != JVal::Obj) return nullptr;
    for (const auto& [key, value] : obj.obj) {
        if (is_alias(normalize_header(key), aliases)) return &value;
    }
    return nullptr;
}

struct ShardPartial {
    std::vector<Rec> recs;
    std::vector<QuarItem> quarantine;
    uint64_t input_rows = 0;
    uint64_t q_missing = 0;
    uint64_t q_nonfinite = 0;
    uint64_t q_out_of_range = 0;
    uint64_t q_unparsable = 0;
    uint64_t q_malformed = 0;
    bool fatal = false;
    std::string error;
};

inline void add_partial_quarantine(ShardPartial& p, int shard, long long line,
                                   std::string id, std::string raw,
                                   const std::string& reason) {
    QuarItem item;
    item.id = std::move(id);
    item.raw = std::move(raw);
    item.reason = reason;
    item.shard = shard;
    item.line = line;
    p.quarantine.push_back(std::move(item));
    if (reason.rfind("missing", 0) == 0) ++p.q_missing;
    else if (reason == "nonfinite" || reason == "nan" || reason == "infinity") ++p.q_nonfinite;
    else if (reason == "out_of_range") ++p.q_out_of_range;
    else if (reason.rfind("unparsable", 0) == 0 || reason == "bad_exponent") ++p.q_unparsable;
    else ++p.q_malformed;
}

inline std::string detect_format(const Options& opt, const Source& src) {
    if (opt.format != "auto") return opt.format;
    const std::string& name = src.name;
    auto ends_with = [&](const char* ext) {
        size_t len = std::strlen(ext);
        return name.size() >= len &&
               name.compare(name.size() - len, len, ext) == 0;
    };
    if (ends_with(".jsonl") || ends_with(".ndjson")) return "jsonl";
    if (ends_with(".json")) return "json";
    if (ends_with(".tsv")) return "tsv";
    return "csv";  // .csv, .txt and unknown extensions use the CSV scanner
}

inline bool process_shard_partial(const Options& opt, const Source& src, int si,
                                  ShardPartial& part, std::string& error) {
    static const CNum kOne = [] { CNum c; c.mant = 1; c.ndig = 1; c.exp = 0; return c; }();
    std::vector<std::string_view> fields;
    const std::string fmt = detect_format(opt, src);
    part.recs.reserve(src.data.size() / 24 + 64);
    part.quarantine.reserve(16);

    auto ingest = [&](long long line, std::string id, std::string_view p_token) {
        CNum num;
        PClass pc = parse_p_view(p_token, num);
        std::string raw_copy(p_token);
        if (pc == PClass::Missing) {
            add_partial_quarantine(part, si, line, std::move(id), std::move(raw_copy), "missing");
            ++part.input_rows;
            return;
        }
        if (pc == PClass::NonFinite) {
            add_partial_quarantine(part, si, line, std::move(id), std::move(raw_copy), "nonfinite");
            ++part.input_rows;
            return;
        }
        if (pc == PClass::Unparsable) {
            add_partial_quarantine(part, si, line, std::move(id), std::move(raw_copy),
                                   "unparsable_number");
            ++part.input_rows;
            return;
        }
        if (num.negative || cmp_cnum(num, kOne) > 0) {
            add_partial_quarantine(part, si, line, std::move(id), std::move(raw_copy),
                                   "out_of_range");
            ++part.input_rows;
            return;
        }
        Rec rec;
        rec.id = std::move(id);
        rec.p = num;
        part.recs.push_back(std::move(rec));
        ++part.input_rows;
    };

    if (fmt == "jsonl" || fmt == "json") {
        if (fmt == "jsonl") {
            size_t line_no = 0;
            size_t pos = 0;
            while (pos < src.data.size()) {
                size_t nl = src.data.find('\n', pos);
                std::string_view line(src.data.data() + pos,
                                      nl == std::string::npos ? src.data.size() - pos : nl - pos);
                ++line_no;
                pos = (nl == std::string::npos) ? src.data.size() : nl + 1;
                std::string trimmed = trim_ws(line);
                if (trimmed.empty() || trimmed[0] == '#') continue;
                JVal jv;
                std::string jerr;
                JsonParser parser(trimmed);
                if (!parser.parse(jv, jerr)) {
                    add_partial_quarantine(part, si, static_cast<long long>(line_no), "",
                                           trimmed.substr(0, 200), "malformed_json");
                    ++part.input_rows;
                    continue;
                }
                if (jv.type == JVal::Obj) {
                    const JVal* pv = find_json_field(jv, p_aliases());
                    const JVal* iv = find_json_field(jv, id_aliases());
                    if (!pv) {
                        add_partial_quarantine(part, si, static_cast<long long>(line_no),
                                               iv ? iv->number_token() : "", "",
                                               "missing:p_column");
                        ++part.input_rows;
                        continue;
                    }
                    std::string pid = iv ? iv->number_token()
                                         : ("row-" + std::to_string(si) + "-" + std::to_string(line_no));
                    ingest(static_cast<long long>(line_no), std::move(pid), pv->number_token());
                } else if (jv.type == JVal::Arr) {
                    if (jv.arr.size() >= 2) {
                        ingest(static_cast<long long>(line_no), jv.arr[0].number_token(),
                               jv.arr[1].number_token());
                    } else if (jv.arr.size() == 1) {
                        ingest(static_cast<long long>(line_no),
                               "row-" + std::to_string(si) + "-" + std::to_string(line_no),
                               jv.arr[0].number_token());
                    } else {
                        add_partial_quarantine(part, si, static_cast<long long>(line_no), "", "",
                                               "malformed_json");
                        ++part.input_rows;
                    }
                } else {
                    add_partial_quarantine(part, si, static_cast<long long>(line_no), "",
                                           trimmed.substr(0, 200), "malformed_json");
                    ++part.input_rows;
                }
            }
            return true;
        }

        JVal root;
        std::string jerr;
        JsonParser parser(std::string_view(src.data.data(), src.data.size()));
        if (!parser.parse(root, jerr)) {
            error = "JSON shard " + src.name + " parse failed: " + jerr;
            return false;
        }
        const JVal* rows = &root;
        if (root.type == JVal::Obj) {
            const JVal* r = root.find_any({"rows", "data", "records", "shards", "items"});
            if (!r || r->type != JVal::Arr) {
                error = "JSON shard " + src.name + " is an object without a rows array";
                return false;
            }
            rows = r;
        }
        if (rows->type != JVal::Arr) {
            error = "JSON shard " + src.name + " does not contain an array of records";
            return false;
        }
        long long line_no = 0;
        for (const JVal& item : rows->arr) {
            ++line_no;
            if (item.type == JVal::Obj) {
                const JVal* pv = find_json_field(item, p_aliases());
                const JVal* iv = find_json_field(item, id_aliases());
                if (!pv) {
                    add_partial_quarantine(part, si, line_no, iv ? iv->number_token() : "", "",
                                           "missing:p_column");
                    ++part.input_rows;
                    continue;
                }
                std::string pid = iv ? iv->number_token()
                                     : ("row-" + std::to_string(si) + "-" + std::to_string(line_no));
                ingest(line_no, std::move(pid), pv->number_token());
            } else if (item.type == JVal::Arr) {
                if (item.arr.size() >= 2)
                    ingest(line_no, item.arr[0].number_token(), item.arr[1].number_token());
                else if (item.arr.size() == 1)
                    ingest(line_no, "row-" + std::to_string(si) + "-" + std::to_string(line_no),
                           item.arr[0].number_token());
            }
        }
        return true;
    }

    const char delim = (fmt == "tsv") ? '\t' : ',';
    size_t pos = 0;
    long long line_no = 0;
    bool header_seen = false;
    int id_idx = -1;
    int p_idx = -1;

    auto process_csv_line = [&](std::string_view line) -> bool {
        ++line_no;
        std::string_view trimmed = trim_view(line);
        if (trimmed.empty() || trimmed[0] == '#') return true;
        split_csv_line(line, delim, fields);
        if (fields.empty()) return true;

        if (!header_seen) {
            header_seen = true;
            int explicit_id = -1, explicit_p = -1;
            if (!opt.id_column.empty()) {
                std::string want = normalize_header(opt.id_column);
                for (size_t c = 0; c < fields.size(); ++c) {
                    if (normalize_header(fields[c]) == want) { explicit_id = static_cast<int>(c); break; }
                }
            }
            if (!opt.p_column.empty()) {
                std::string want = normalize_header(opt.p_column);
                for (size_t c = 0; c < fields.size(); ++c) {
                    if (normalize_header(fields[c]) == want) { explicit_p = static_cast<int>(c); break; }
                }
            }
            int auto_id = -1, auto_p = -1;
            for (size_t c = 0; c < fields.size(); ++c) {
                std::string norm = normalize_header(fields[c]);
                if (auto_p < 0 && is_alias(norm, p_aliases())) auto_p = static_cast<int>(c);
                if (auto_id < 0 && is_alias(norm, id_aliases())) auto_id = static_cast<int>(c);
            }
            bool explicit_requested = !opt.id_column.empty() || !opt.p_column.empty();
            bool looks_header = explicit_requested || auto_p >= 0 || explicit_p >= 0 ||
                                explicit_id >= 0 || auto_id >= 0;
            if (explicit_p >= 0) p_idx = explicit_p;
            else if (auto_p >= 0) p_idx = auto_p;
            if (explicit_id >= 0) id_idx = explicit_id;
            else if (auto_id >= 0) id_idx = auto_id;
            if (looks_header) {
                if (p_idx < 0) {
                    error = "cannot locate p-value column in header of shard " + src.name +
                            (opt.p_column.empty() ? "" : " (--p-column=" + opt.p_column + ")");
                    return false;
                }
                if (!opt.id_column.empty() && id_idx < 0) {
                    error = "cannot locate id column in header of shard " + src.name +
                            " (--id-column=" + opt.id_column + ")";
                    return false;
                }
                return true;
            }
            id_idx = fields.size() >= 2 ? 0 : -1;
            p_idx = fields.size() >= 2 ? 1 : 0;
        }

        if (p_idx < 0 || static_cast<size_t>(p_idx) >= fields.size()) {
            add_partial_quarantine(part, si, line_no, "",
                                   std::string(line.substr(0, std::min<size_t>(line.size(), 200))),
                                   "malformed_column_count");
            ++part.input_rows;
            return true;
        }
        std::string pid;
        if (id_idx >= 0 && static_cast<size_t>(id_idx) < fields.size()) pid.assign(fields[id_idx]);
        if (pid.empty()) pid = "row-" + std::to_string(si) + "-" + std::to_string(line_no);
        ingest(line_no, std::move(pid), fields[p_idx]);
        return true;
    };

    while (pos < src.data.size()) {
        size_t nl = src.data.find('\n', pos);
        std::string_view line(src.data.data() + pos,
                              nl == std::string::npos ? src.data.size() - pos : nl - pos);
        pos = (nl == std::string::npos) ? src.data.size() : nl + 1;
        if (!process_csv_line(line)) return false;
    }
    return true;
}

// Pre-sized open-addressing dedup table with packed hash+record slots and a
// load factor at or below 0.5, so the serial merge does not rehash and
// probes stay short.
struct DedupTable {
    struct Slot {
        uint32_t hash32 = 0;
        uint32_t rec = EMPTY_SLOT;
    };
    std::vector<Slot> slots;
    size_t mask = 0;

    explicit DedupTable(uint64_t expected_rows) {
        size_t cap = 1;
        size_t wanted = static_cast<size_t>(expected_rows) * 4 / 3 + 1;  // load <= ~0.75
        while (cap < wanted) cap <<= 1;
        slots.assign(cap, Slot{});
        mask = cap - 1;
    }

    void insert(uint32_t rec, uint64_t h) {
        uint32_t h32 = static_cast<uint32_t>(h ^ (h >> 32));
        size_t pos = static_cast<size_t>(h) & mask;
        while (slots[pos].rec != EMPTY_SLOT) pos = (pos + 1) & mask;
        slots[pos] = Slot{h32, rec};
    }
};

inline bool process_pipeline(const Options& opt, const std::vector<Source>& sources,
                             Result& res, std::string& error) {
    auto t0 = std::chrono::steady_clock::now();

    ParsedP qp = parse_p_token(opt.q_text);
    if (qp.kind != PTokenKind::Number || qp.negative ||
        cmp_decimal(qp.dec, Decimal{"1", 0}) > 0) {
        error = "invalid FDR budget q (need a decimal in [0,1]): " + opt.q_text;
        return false;
    }
    res.q_text = opt.q_text;
    res.qdec = qp.dec;
    res.qapprox = qp.approx;
    res.shard_count = sources.size();

    int hw = static_cast<int>(std::thread::hardware_concurrency());
    if (hw <= 0) hw = 4;
    int threads = opt.threads > 0 ? opt.threads : hw;
    threads = std::max(1, std::min(threads, hw * 2));
    int parse_workers = std::max(1, std::min(threads, static_cast<int>(sources.size())));
    res.threads_used = parse_workers;

    std::vector<ShardPartial> parts(sources.size());
    if (parse_workers == 1) {
        for (size_t i = 0; i < sources.size(); ++i) {
            if (!process_shard_partial(opt, sources[i], static_cast<int>(i), parts[i],
                                       parts[i].error)) {
                error = parts[i].error;
                return false;
            }
        }
    } else {
        std::atomic<size_t> cursor{0};
        std::vector<std::thread> pool;
        pool.reserve(static_cast<size_t>(parse_workers));
        for (int w = 0; w < parse_workers; ++w) {
            pool.emplace_back([&]() {
                while (true) {
                    size_t i = cursor.fetch_add(1, std::memory_order_relaxed);
                    if (i >= sources.size()) break;
                    process_shard_partial(opt, sources[i], static_cast<int>(i),
                                          parts[i], parts[i].error);
                    if (!parts[i].error.empty()) parts[i].fatal = true;
                }
            });
        }
        for (auto& th : pool) th.join();
        for (size_t i = 0; i < parts.size(); ++i) {
            if (parts[i].fatal) {
                error = parts[i].error;
                if (error.empty()) error = "shard processing failed";
                return false;
            }
        }
    }
    auto t_parse_end = std::chrono::steady_clock::now();
    res.stage_parse = std::chrono::duration<double>(t_parse_end - t0).count();

    // Deterministic serial merge: counts, quarantine order and global dedup.
    uint64_t total_valid_rows = 0;
    for (const ShardPartial& p : parts) {
        res.input_rows += p.input_rows;
        res.q_missing += p.q_missing;
        res.q_nonfinite += p.q_nonfinite;
        res.q_out_of_range += p.q_out_of_range;
        res.q_unparsable += p.q_unparsable;
        res.q_malformed += p.q_malformed;
        total_valid_rows += static_cast<uint64_t>(p.recs.size());
        res.quarantine.insert(res.quarantine.end(),
                              std::make_move_iterator(p.quarantine.begin()),
                              std::make_move_iterator(p.quarantine.end()));
    }
    Pow10Table p10(4096);

    // Deterministic serial global dedup over the shard-ordered records.
    res.recs.reserve(static_cast<size_t>(total_valid_rows));
    DedupTable table(total_valid_rows);
    for (ShardPartial& part : parts) {
        std::vector<Rec>& precs = part.recs;
        for (size_t ri = 0; ri < precs.size(); ++ri) {
            Rec& rec = precs[ri];
            if (ri + 1 < precs.size()) {
                uint64_t next_h = fnv1a64(precs[ri + 1].id);
                __builtin_prefetch(
                    &table.slots[static_cast<size_t>(next_h) & table.mask], 0, 0);
            }
            uint64_t h = fnv1a64(rec.id);
            rec.id_hash = h;
            uint32_t h32 = static_cast<uint32_t>(h ^ (h >> 32));
            size_t pos = static_cast<size_t>(h) & table.mask;
            uint32_t existing = EMPTY_SLOT;
            while (table.slots[pos].rec != EMPTY_SLOT) {
                uint32_t ridx = table.slots[pos].rec;
                if (table.slots[pos].hash32 == h32 && res.recs[ridx].id == rec.id) {
                    existing = ridx;
                    break;
                }
                pos = (pos + 1) & table.mask;
            }
            if (existing != EMPTY_SLOT) {
                ++res.duplicate_rows;
                Rec& old = res.recs[existing];
                if (cmp_cnum(rec.p, old.p) != 0) {
                    ++res.duplicate_conflicts;
                    if (cmp_cnum(rec.p, old.p) < 0) old.p = rec.p;
                }
                continue;
            }
            uint32_t idx = static_cast<uint32_t>(res.recs.size());
            res.recs.push_back(std::move(rec));
            table.insert(idx, h);
        }
    }
    std::vector<ShardPartial>().swap(parts);
    auto t_merge_end = std::chrono::steady_clock::now();
    res.stage_merge = std::chrono::duration<double>(t_merge_end - t_parse_end).count();

    res.m = static_cast<uint64_t>(res.recs.size());
    radix_sort_canonical(res);
    auto t_sort_end = std::chrono::steady_clock::now();
    res.stage_sort = std::chrono::duration<double>(t_sort_end - t_merge_end).count();

    res.k = 0;
    for (uint64_t ii = res.m; ii >= 1; --ii) {
        uint32_t idx = res.order[static_cast<size_t>(ii - 1)];
        if (bh_le_cnum(res.recs[idx].p, res.qdec, res.qapprox, ii, res.m, p10)) {
            res.k = ii;
            break;
        }
    }

    if (res.k > 0) {
        const Rec& br = res.recs[res.order[static_cast<size_t>(res.k - 1)]];
        res.boundary.has = true;
        res.boundary.rank = res.k;
        res.boundary.pnum = br.p;
        res.boundary.p_plain = cnum_plain(br.p);
        res.boundary.p_sci = cnum_scientific(br.p);

        BigUInt num(res.qdec.digits);
        num.mul_small(res.k);
        if (res.qdec.exp > 0) {
            if (static_cast<size_t>(res.qdec.exp) < p10.pow10.size())
                num.mul(p10.pow10[static_cast<size_t>(res.qdec.exp)]);
        }
        BigUInt den("1");
        den.mul_small(res.m);
        if (res.qdec.exp < 0) {
            long long k10 = -static_cast<long long>(res.qdec.exp);
            if (static_cast<size_t>(k10) < p10.pow10.size())
                den.mul(p10.pow10[static_cast<size_t>(k10)]);
            else for (long long k = 0; k < k10; ++k) den.mul_small(10);
        }
        res.boundary.crit_num = num.to_decimal();
        res.boundary.crit_den = den.to_decimal();
    }
    auto t_bh_end = std::chrono::steady_clock::now();
    res.stage_bh = std::chrono::duration<double>(t_bh_end - t_sort_end).count();

    if (opt.compute_fingerprint) {
    uint64_t fp = 1469598103934665603ULL;
    constexpr uint64_t FP_PRIME = 1099511628211ULL;
    auto fp_word = [&](uint64_t w) {
        fp ^= w + 0x9e3779b97f4a7c15ULL + (fp << 6) + (fp >> 2);
        fp *= FP_PRIME;
    };
    auto fp_update = [&](const std::string& s) {
        for (unsigned char c : s) {
            fp ^= static_cast<uint64_t>(c);
            fp *= FP_PRIME;
        }
    };
    for (size_t pos = 0; pos < res.order.size(); ++pos) {
        const Rec& r = res.recs[res.order[pos]];
        if (pos + 24 < res.order.size())
            __builtin_prefetch(&res.recs[res.order[pos + 24]], 0, 0);
        uint64_t rank = static_cast<uint64_t>(pos + 1);
        uint8_t disc = (pos < res.k) ? 1 : 0;
        fp_word(rank | (static_cast<uint64_t>(disc) << 63));
        fp_word(r.id_hash);
        fp_word(r.p.mant);
        uint64_t ptag = (static_cast<uint64_t>(static_cast<uint32_t>(r.p.exp)) << 32) |
                        (static_cast<uint64_t>(r.p.ndig) << 16) |
                        (r.p.wide ? 1ULL << 8 : 0) |
                        (r.p.negative ? 1ULL : 0);
        fp_word(ptag);
        if (r.p.wide) fp_update(r.p.digits);
    }
    char hex[17];
    std::snprintf(hex, sizeof(hex), "%016llx", static_cast<unsigned long long>(fp));
    res.fingerprint = hex;
    } else {
        res.fingerprint.clear();
    }

    auto t1 = std::chrono::steady_clock::now();
    res.elapsed_seconds = std::chrono::duration<double>(t1 - t0).count();
    res.stage_fp = std::chrono::duration<double>(t1 - t_bh_end).count();
    if (std::getenv("MHF_STAGE_TIMING") != nullptr) {
        std::fprintf(stderr,
                     "[mhf-stage] threads=%d rows=%llu parse=%.4f merge=%.4f sort=%.4f bh=%.4f fp=%.4f total=%.4f\n",
                     res.threads_used, static_cast<unsigned long long>(res.input_rows),
                     res.stage_parse, res.stage_merge, res.stage_sort, res.stage_bh,
                     res.stage_fp, res.elapsed_seconds);
    }
    return true;
}

}  // namespace mhf
