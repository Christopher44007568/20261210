// paircorr native core: pairwise-deletion correlation sufficient statistics.
//
// For every unordered variable pair (i, j), only rows where BOTH cells are
// finite observed values contribute.  Each pair keeps a numerically stable
// parallel-Welford summary (count + means + centered sums of squares/cross
// products) in 80-bit long double.  Shard merge is the exact parallel
// Welford combination, so merged statistics equal a single-pass accumulation
// up to floating-point rounding.  No raw rows are retained: state is O(V^2).

#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace {

constexpr char kMagic[4] = {'P', 'C', 'R', 'R'};
constexpr std::uint16_t kFormatVersion = 1;

// Status codes returned by pc_report.  Keep in sync with paircorr/core.py.
constexpr int kStatusOk = 0;
constexpr int kStatusInsufficient = 1;
constexpr int kStatusZeroVarX = 2;
constexpr int kStatusZeroVarY = 3;
constexpr int kStatusZeroVarBoth = 4;

struct PairState {
    std::int64_t n = 0;
    long double mx = 0.0L;
    long double my = 0.0L;
    long double sxx = 0.0L;
    long double syy = 0.0L;
    long double sxy = 0.0L;
};

struct VarState {
    std::int64_t n = 0;
    long double mx = 0.0L;
    long double sxx = 0.0L;
};

struct Acc {
    int v = 0;
    std::size_t p = 0;
    std::vector<PairState> pairs;
    std::vector<VarState> vars;
    std::int64_t total_rows = 0;
    std::int64_t missing_cells = 0;
};

// Canonical triangular index for 0 <= i < j < v.
inline std::size_t pair_index(int v, int i, int j) {
    return static_cast<std::size_t>(i) * static_cast<std::size_t>(v - 1)
         - static_cast<std::size_t>(i) * static_cast<std::size_t>(i - 1) / 2
         + static_cast<std::size_t>(j - i - 1);
}

inline void add_pair(PairState& s, long double x, long double y) {
    if (s.n == 0) {
        s.n = 1;
        s.mx = x;
        s.my = y;
        return;
    }
    const long double old_n = static_cast<long double>(s.n);
    const long double new_n = old_n + 1.0L;
    const long double dx = x - s.mx;
    const long double dy = y - s.my;
    const long double mx_new = s.mx + dx / new_n;
    const long double my_new = s.my + dy / new_n;
    // Cross product uses the old-x deviation and the new-y mean (Welford).
    s.sxy += dx * (y - my_new);
    s.sxx += dx * (x - mx_new);
    s.syy += dy * (y - my_new);
    s.mx = mx_new;
    s.my = my_new;
    ++s.n;
}

inline void add_var(VarState& s, long double x) {
    if (s.n == 0) {
        s.n = 1;
        s.mx = x;
        return;
    }
    const long double old_n = static_cast<long double>(s.n);
    const long double new_n = old_n + 1.0L;
    const long double dx = x - s.mx;
    const long double mx_new = s.mx + dx / new_n;
    s.sxx += dx * (x - mx_new);
    s.mx = mx_new;
    ++s.n;
}

inline void merge_pair(PairState& dst, const PairState& src) {
    if (src.n == 0) {
        return;
    }
    if (dst.n == 0) {
        dst = src;
        return;
    }
    const long double na = static_cast<long double>(dst.n);
    const long double nb = static_cast<long double>(src.n);
    const long double n = na + nb;
    const long double dx = src.mx - dst.mx;
    const long double dy = src.my - dst.my;
    const long double wb = nb / n;
    dst.mx += dx * wb;
    dst.my += dy * wb;
    const long double between = na * nb / n;
    dst.sxx += src.sxx + dx * dx * between;
    dst.syy += src.syy + dy * dy * between;
    dst.sxy += src.sxy + dx * dy * between;
    dst.n = static_cast<std::int64_t>(n);
}

inline void merge_var(VarState& dst, const VarState& src) {
    if (src.n == 0) {
        return;
    }
    if (dst.n == 0) {
        dst = src;
        return;
    }
    const long double na = static_cast<long double>(dst.n);
    const long double nb = static_cast<long double>(src.n);
    const long double n = na + nb;
    const long double dx = src.mx - dst.mx;
    dst.mx += dx * (nb / n);
    dst.sxx += src.sxx + dx * dx * (na * nb / n);
    dst.n = static_cast<std::int64_t>(n);
}

inline bool finite_double(double x) { return std::isfinite(x); }

}  // namespace

extern "C" {

const char* pc_version(void) { return "paircorr-core/1.0"; }

void* pc_new(int v) {
    if (v <= 0 || v > 100000) {
        return nullptr;
    }
    Acc* acc = new (std::nothrow) Acc();
    if (acc == nullptr) {
        return nullptr;
    }
    acc->v = v;
    acc->p = static_cast<std::size_t>(v) * static_cast<std::size_t>(v - 1) / 2;
    acc->pairs.assign(acc->p, PairState{});
    acc->vars.assign(static_cast<std::size_t>(v), VarState{});
    return static_cast<void*>(acc);
}

void pc_free(void* handle) {
    delete static_cast<Acc*>(handle);
}

int pc_variables(const void* handle) {
    const Acc* acc = static_cast<const Acc*>(handle);
    return acc == nullptr ? -1 : acc->v;
}

std::size_t pc_pair_count(const void* handle) {
    const Acc* acc = static_cast<const Acc*>(handle);
    return acc == nullptr ? 0 : acc->p;
}

// Compact in-memory size of the canonical sufficient-statistic payload
// (one 48-byte double-record per pair + 24 bytes per variable).
std::size_t pc_state_bytes(const void* handle) {
    const Acc* acc = static_cast<const Acc*>(handle);
    if (acc == nullptr) {
        return 0;
    }
    return acc->p * sizeof(double) * 6 + static_cast<std::size_t>(acc->v) * sizeof(double) * 3;
}

// Native struct footprint actually resident (long double fields).
std::size_t pc_native_struct_bytes(const void* handle) {
    const Acc* acc = static_cast<const Acc*>(handle);
    if (acc == nullptr) {
        return 0;
    }
    return acc->p * sizeof(PairState) + static_cast<std::size_t>(acc->v) * sizeof(VarState);
}

std::int64_t pc_total_rows(const void* handle) {
    const Acc* acc = static_cast<const Acc*>(handle);
    return acc == nullptr ? 0 : acc->total_rows;
}

// Process one row.  Missing/non-finite cells must be encoded as NaN (or any
// non-finite double) in vals.  Only pairs with both cells finite are updated
// (pairwise deletion).  Returns the number of missing cells in the row, or
// -1 on invalid arguments.
int pc_update_row(void* handle, const double* vals, int v) {
    Acc* acc = static_cast<Acc*>(handle);
    if (acc == nullptr || vals == nullptr || v != acc->v) {
        return -1;
    }
    ++acc->total_rows;
    const int nvar = acc->v;
    int present[1024];  // V is bounded by pc_new; keep stack fast path.
    int npresent = 0;
    int missing = 0;
    for (int i = 0; i < nvar; ++i) {
        if (finite_double(vals[i])) {
            if (npresent < 1024) {
                present[npresent++] = i;
            }
            add_var(acc->vars[static_cast<std::size_t>(i)],
                    static_cast<long double>(vals[i]));
        } else {
            ++acc->missing_cells;
            ++missing;
        }
    }
    for (int a = 0; a < npresent; ++a) {
        const int i = present[a];
        const long double xi = static_cast<long double>(vals[i]);
        for (int b = a + 1; b < npresent; ++b) {
            const int j = present[b];
            const long double yj = static_cast<long double>(vals[j]);
            add_pair(acc->pairs[pair_index(nvar, i, j)], xi, yj);
        }
    }
    return missing;
}

// Bulk row update: data is R*V doubles, row-major, NaN marks missing.
int pc_update_rows(void* handle, const double* data, std::int64_t rows, int v) {
    Acc* acc = static_cast<Acc*>(handle);
    if (acc == nullptr || data == nullptr || rows < 0 || v != acc->v) {
        return -1;
    }
    int total_missing = 0;
    for (std::int64_t r = 0; r < rows; ++r) {
        const double* row = data + static_cast<std::size_t>(r) * static_cast<std::size_t>(v);
        int rc = pc_update_row(handle, row, v);
        if (rc < 0) {
            return rc;
        }
        total_missing += rc;
    }
    return total_missing;
}

// Update a single named-index pair observation (both values must be finite).
int pc_update_pair(void* handle, int i, int j, double x, double y) {
    Acc* acc = static_cast<Acc*>(handle);
    if (acc == nullptr || i == j || i < 0 || j < 0 || i >= acc->v || j >= acc->v) {
        return -1;
    }
    if (!finite_double(x) || !finite_double(y)) {
        return -2;
    }
    if (i > j) {
        std::swap(i, j);
        std::swap(x, y);
    }
    add_pair(acc->pairs[pair_index(acc->v, i, j)],
             static_cast<long double>(x), static_cast<long double>(y));
    return 0;
}

// Merge all pair/variable summaries from src into dst (same V).
int pc_merge(void* dst_handle, const void* src_handle) {
    Acc* dst = static_cast<Acc*>(dst_handle);
    const Acc* src = static_cast<const Acc*>(src_handle);
    if (dst == nullptr || src == nullptr || dst->v != src->v) {
        return -1;
    }
    for (std::size_t k = 0; k < dst->p; ++k) {
        merge_pair(dst->pairs[k], src->pairs[k]);
    }
    for (int i = 0; i < dst->v; ++i) {
        merge_var(dst->vars[static_cast<std::size_t>(i)],
                  src->vars[static_cast<std::size_t>(i)]);
    }
    dst->total_rows += src->total_rows;
    dst->missing_cells += src->missing_cells;
    return 0;
}

std::size_t pc_serialized_size(const void* handle) {
    const Acc* acc = static_cast<const Acc*>(handle);
    if (acc == nullptr) {
        return 0;
    }
    return 4 + 2 + 4 + 8
         + acc->p * (sizeof(std::int64_t) + 5 * sizeof(double))
         + static_cast<std::size_t>(acc->v) * (sizeof(std::int64_t) + 2 * sizeof(double));
}

// Serialize canonical double payload.  Returns bytes written, 0 on error.
std::size_t pc_serialize(const void* handle, void* buffer, std::size_t capacity) {
    const Acc* acc = static_cast<const Acc*>(handle);
    if (acc == nullptr || buffer == nullptr) {
        return 0;
    }
    const std::size_t need = pc_serialized_size(handle);
    if (capacity < need) {
        return 0;
    }
    unsigned char* out = static_cast<unsigned char*>(buffer);
    std::size_t pos = 0;
    std::memcpy(out + pos, kMagic, 4);
    pos += 4;
    const std::uint16_t version = kFormatVersion;
    std::memcpy(out + pos, &version, 2);
    pos += 2;
    const std::uint32_t v32 = static_cast<std::uint32_t>(acc->v);
    std::memcpy(out + pos, &v32, 4);
    pos += 4;
    const std::uint64_t p64 = static_cast<std::uint64_t>(acc->p);
    std::memcpy(out + pos, &p64, 8);
    pos += 8;
    auto write_i64 = [&](std::int64_t value) {
        std::memcpy(out + pos, &value, sizeof(value));
        pos += sizeof(value);
    };
    auto write_f64 = [&](long double value) {
        double d = static_cast<double>(value);
        std::memcpy(out + pos, &d, sizeof(d));
        pos += sizeof(d);
    };
    for (const PairState& s : acc->pairs) {
        write_i64(s.n);
        write_f64(s.mx);
        write_f64(s.my);
        write_f64(s.sxx);
        write_f64(s.syy);
        write_f64(s.sxy);
    }
    for (const VarState& s : acc->vars) {
        write_i64(s.n);
        write_f64(s.mx);
        write_f64(s.sxx);
    }
    return pos;
}

// Deserialize a blob produced by pc_serialize into a fresh accumulator.
void* pc_deserialize(const void* buffer, std::size_t length) {
    if (buffer == nullptr || length < 18) {
        return nullptr;
    }
    const unsigned char* in = static_cast<const unsigned char*>(buffer);
    std::size_t pos = 0;
    if (std::memcmp(in + pos, kMagic, 4) != 0) {
        return nullptr;
    }
    pos += 4;
    std::uint16_t version = 0;
    std::memcpy(&version, in + pos, 2);
    pos += 2;
    if (version != kFormatVersion) {
        return nullptr;
    }
    std::uint32_t v32 = 0;
    std::memcpy(&v32, in + pos, 4);
    pos += 4;
    std::uint64_t p64 = 0;
    std::memcpy(&p64, in + pos, 8);
    pos += 8;
    if (v32 == 0 || v32 > 100000) {
        return nullptr;
    }
    const int v = static_cast<int>(v32);
    const std::size_t expected_p = static_cast<std::size_t>(v) * (v - 1) / 2;
    if (static_cast<std::size_t>(p64) != expected_p) {
        return nullptr;
    }
    const std::size_t need = 18
        + expected_p * (sizeof(std::int64_t) + 5 * sizeof(double))
        + static_cast<std::size_t>(v) * (sizeof(std::int64_t) + 2 * sizeof(double));
    if (length < need) {
        return nullptr;
    }
    Acc* acc = new (std::nothrow) Acc();
    if (acc == nullptr) {
        return nullptr;
    }
    acc->v = v;
    acc->p = expected_p;
    acc->pairs.assign(expected_p, PairState{});
    acc->vars.assign(static_cast<std::size_t>(v), VarState{});
    auto read_i64 = [&](std::int64_t& value) {
        std::memcpy(&value, in + pos, sizeof(value));
        pos += sizeof(value);
    };
    auto read_f64 = [&](long double& value) {
        double d = 0.0;
        std::memcpy(&d, in + pos, sizeof(d));
        pos += sizeof(d);
        value = static_cast<long double>(d);
    };
    for (PairState& s : acc->pairs) {
        read_i64(s.n);
        read_f64(s.mx);
        read_f64(s.my);
        read_f64(s.sxx);
        read_f64(s.syy);
        read_f64(s.sxy);
    }
    for (VarState& s : acc->vars) {
        read_i64(s.n);
        read_f64(s.mx);
        read_f64(s.sxx);
    }
    return static_cast<void*>(acc);
}

// Compute the full V x V report.  counts_out/corr_out/status_out must each
// point to at least V*V elements (int64 / double / int32).  Returns 0 on ok.
int pc_report(const void* handle, std::int64_t* counts_out, double* corr_out,
              std::int32_t* status_out) {
    const Acc* acc = static_cast<const Acc*>(handle);
    if (acc == nullptr || counts_out == nullptr || corr_out == nullptr ||
        status_out == nullptr) {
        return -1;
    }
    const int v = acc->v;
    for (int i = 0; i < v * v; ++i) {
        counts_out[i] = 0;
        corr_out[i] = 0.0;
        status_out[i] = kStatusInsufficient;
    }
    for (int i = 0; i < v; ++i) {
        const VarState& vs = acc->vars[static_cast<std::size_t>(i)];
        counts_out[i * v + i] = vs.n;
        if (vs.n >= 2 && vs.sxx > 0.0L) {
            corr_out[i * v + i] = 1.0;
            status_out[i * v + i] = kStatusOk;
        } else if (vs.n < 2) {
            status_out[i * v + i] = kStatusInsufficient;
        } else {
            status_out[i * v + i] = kStatusZeroVarX;
        }
    }
    for (int i = 0; i < v; ++i) {
        for (int j = i + 1; j < v; ++j) {
            const PairState& s = acc->pairs[pair_index(v, i, j)];
            const int oi = i * v + j;
            const int oj = j * v + i;
            counts_out[oi] = s.n;
            counts_out[oj] = s.n;
            int status = kStatusOk;
            double r = 0.0;
            if (s.n < 2) {
                status = kStatusInsufficient;
            } else {
                const long double denom = std::sqrt(s.sxx * s.syy);
                const bool zx = !(s.sxx > 0.0L);
                const bool zy = !(s.syy > 0.0L);
                if (zx && zy) {
                    status = kStatusZeroVarBoth;
                } else if (zx) {
                    status = kStatusZeroVarX;
                } else if (zy) {
                    status = kStatusZeroVarY;
                } else {
                    long double rr = s.sxy / denom;
                    if (rr > 1.0L) rr = 1.0L;
                    if (rr < -1.0L) rr = -1.0L;
                    r = static_cast<double>(rr);
                }
            }
            status_out[oi] = status;
            status_out[oj] = status;
            corr_out[oi] = r;
            corr_out[oj] = r;
        }
    }
    return 0;
}

}  // extern "C"
