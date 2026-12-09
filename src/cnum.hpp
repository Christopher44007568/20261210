#pragma once

// Compact exact finite-decimal value for the hot record path.
//
// A canonical decimal token is represented as `mant * 10^exp` where `mant`
// is the significant-digit integer with trailing zeros removed.  Every
// realistic p-value token (binary64 round-trip text has at most 17
// significant digits) fits in uint64, so ordering and the BH screen are
// allocation-free integer operations.  Tokens with more than 19 significant
// digits transparently fall back to an exact digit string (`wide`).

#include "decimal.hpp"

#include <algorithm>
#include <cstring>
#include <cstdint>
#include <cstdlib>
#include <string>
#include <string_view>

namespace mhf {

struct CNum {
    uint64_t mant = 0;       // canonical mantissa; 0 for zero
    int32_t exp = 0;         // value = mant * 10^exp
    uint8_t ndig = 1;        // decimal digit count of mant
    bool negative = false;
    bool wide = false;       // > 19 significant digits
    std::string digits;      // wide only: canonical digit string
    int32_t wide_exp = 0;
    double approx = 0.0;     // strtod screen value
    uint64_t dkey = 0;       // order-preserving bits of approx (radix coarse key)
};

inline uint64_t pow10_u64(int k) {
    static const uint64_t table[20] = {
        1ULL, 10ULL, 100ULL, 1000ULL, 10000ULL, 100000ULL, 1000000ULL,
        10000000ULL, 100000000ULL, 1000000000ULL, 10000000000ULL,
        100000000000ULL, 1000000000000ULL, 10000000000000ULL,
        100000000000000ULL, 1000000000000000ULL, 10000000000000000ULL,
        100000000000000000ULL, 1000000000000000000ULL, 10000000000000000000ULL};
    if (k < 0) return 1;
    if (k >= 20) return table[19];
    return table[k];
}

inline int digit_count_u64(uint64_t m) {
    int n = 1;
    uint64_t t = 10;
    while (n < 19 && m >= t) {
        t *= 10;
        ++n;
    }
    return n;
}

inline Decimal cnum_to_decimal(const CNum& c) {
    Decimal d;
    if (c.wide) {
        d.digits = c.digits;
        d.exp = c.wide_exp;
    } else if (c.mant == 0) {
        d.digits = "0";
        d.exp = 0;
    } else {
        d.digits = std::to_string(c.mant);
        d.exp = static_cast<int>(c.exp);
    }
    return d;
}

// Exact three-way comparison of two non-negative canonical decimals.
inline int cmp_cnum(const CNum& a, const CNum& b) {
    if (a.wide || b.wide) return cmp_decimal(cnum_to_decimal(a), cnum_to_decimal(b));
    if (a.mant == 0 || b.mant == 0) {
        if (a.mant == 0 && b.mant == 0) return 0;
        return a.mant == 0 ? -1 : 1;
    }
    int64_t lead_a = static_cast<int64_t>(a.exp) + a.ndig - 1;
    int64_t lead_b = static_cast<int64_t>(b.exp) + b.ndig - 1;
    if (lead_a != lead_b) return lead_a < lead_b ? -1 : 1;
    if (a.ndig == b.ndig) {
        if (a.mant == b.mant) return 0;
        return a.mant < b.mant ? -1 : 1;
    }
    if (a.ndig < b.ndig) {
        uint64_t scaled = a.mant * pow10_u64(static_cast<int>(b.ndig - a.ndig));
        if (scaled == b.mant) return 0;
        return scaled < b.mant ? -1 : 1;
    }
    uint64_t scaled = b.mant * pow10_u64(static_cast<int>(a.ndig - b.ndig));
    if (a.mant == scaled) return 0;
    return a.mant < scaled ? -1 : 1;
}

inline std::string cnum_scientific(const CNum& c) {
    if (c.wide) return decimal_scientific(cnum_to_decimal(c));
    if (c.mant == 0) return "0";
    std::string digits = std::to_string(c.mant);
    std::string out;
    out.reserve(digits.size() + 12);
    out.push_back(digits[0]);
    if (digits.size() > 1) {
        out.push_back('.');
        out.append(digits, 1, std::string::npos);
    }
    long long lead = static_cast<long long>(c.exp) + digits.size() - 1;
    out.push_back('e');
    if (lead >= 0) out.push_back('+');
    out += std::to_string(lead);
    return out;
}

inline std::string cnum_plain(const CNum& c) {
    if (c.wide) return decimal_plain(cnum_to_decimal(c));
    if (c.mant == 0) return "0";
    std::string digits = std::to_string(c.mant);
    long long shift = -static_cast<long long>(c.exp);
    long long len = static_cast<long long>(digits.size());
    long long out_len = std::max(len, 0LL) + std::max(shift, 0LL) + 2;
    if (out_len > 4096) return cnum_scientific(c);
    if (c.exp >= 0) {
        std::string out = digits;
        out.append(static_cast<size_t>(c.exp), '0');
        return out;
    }
    if (shift < len) {
        std::string out;
        out.append(digits, 0, static_cast<size_t>(len - shift));
        out.push_back('.');
        out.append(digits, static_cast<size_t>(len - shift), std::string::npos);
        return out;
    }
    if (shift == len) return "0." + digits;
    return "0." + std::string(static_cast<size_t>(shift - len), '0') + digits;
}

enum class PClass { Number, Missing, NonFinite, Unparsable };

inline bool iequals_ascii(std::string_view s, const char* lit) {
    size_t i = 0;
    for (; i < s.size() && lit[i] != '\0'; ++i) {
        char a = s[i];
        char b = lit[i];
        if (a >= 'A' && a <= 'Z') a = static_cast<char>(a + ('a' - 'A'));
        if (a != b) return false;
    }
    return i == s.size() && lit[i] == '\0';
}

// Parse one raw p-value token into a compact CNum.  Marker classification is
// allocation-free; only the rare wide-number path builds a digit string.
inline PClass parse_p_view(std::string_view raw, CNum& out) {
    std::string_view t = raw;
    while (!t.empty() && (t.front() == ' ' || t.front() == '\t' ||
                          t.front() == '\r' || t.front() == '\n')) t.remove_prefix(1);
    while (!t.empty() && (t.back() == ' ' || t.back() == '\t' ||
                          t.back() == '\r' || t.back() == '\n')) t.remove_suffix(1);
    if (t.empty()) return PClass::Missing;

    if (iequals_ascii(t, "na") || iequals_ascii(t, "n/a") ||
        iequals_ascii(t, "n.a.") || iequals_ascii(t, "n.a") ||
        iequals_ascii(t, "null") || iequals_ascii(t, "none") ||
        iequals_ascii(t, "nil") || iequals_ascii(t, "missing") ||
        iequals_ascii(t, "missing_value") || iequals_ascii(t, "unknown") ||
        iequals_ascii(t, "?") || iequals_ascii(t, ".")) {
        return PClass::Missing;
    }
    if (iequals_ascii(t, "nan") || iequals_ascii(t, "+nan") ||
        iequals_ascii(t, "-nan")) {
        return PClass::NonFinite;
    }
    if (iequals_ascii(t, "inf") || iequals_ascii(t, "+inf") ||
        iequals_ascii(t, "-inf") || iequals_ascii(t, "infinity") ||
        iequals_ascii(t, "+infinity") || iequals_ascii(t, "-infinity")) {
        return PClass::NonFinite;
    }

    size_t i = 0;
    if (t[i] == '+' || t[i] == '-') {
        out.negative = (t[i] == '-');
        ++i;
    }

    uint64_t mant = 0;
    int frac_digits = 0;
    int raw_digits = 0;
    bool seen_digit = false;
    bool seen_dot = false;
    bool overflow = false;
    std::string wide_digits;

    while (i < t.size()) {
        char c = t[i];
        if (c >= '0' && c <= '9') {
            int d = c - '0';
            seen_digit = true;
            ++raw_digits;
            if (seen_dot) ++frac_digits;
            if (overflow) {
                overflow = true;
                wide_digits.push_back(c);
            } else if (raw_digits > 19 ||
                       mant > (UINT64_MAX - static_cast<uint64_t>(d)) / 10) {
                overflow = true;
                wide_digits = std::to_string(mant);
                wide_digits.push_back(c);
            } else {
                mant = mant * 10 + static_cast<uint64_t>(d);
            }
            ++i;
        } else if (c == '.' && !seen_dot) {
            seen_dot = true;
            ++i;
        } else {
            break;
        }
    }

    int explicit_exp = 0;
    if (i < t.size() && (t[i] == 'e' || t[i] == 'E')) {
        ++i;
        int sign = 1;
        if (i < t.size() && (t[i] == '+' || t[i] == '-')) {
            if (t[i] == '-') sign = -1;
            ++i;
        }
        int e = 0;
        bool exp_digit = false;
        while (i < t.size() && t[i] >= '0' && t[i] <= '9') {
            e = e * 10 + (t[i] - '0');
            if (e > 1000000) e = 1000000;
            exp_digit = true;
            ++i;
        }
        if (!exp_digit) return PClass::Unparsable;
        explicit_exp = sign * e;
    }

    if (i != t.size() || !seen_digit) return PClass::Unparsable;

    // t is a view into an owning NUL-terminated buffer (file text or a JSON
    // token string); strtod stops at the delimiter after the number.
    out.approx = std::strtod(t.data(), nullptr);
    std::memcpy(&out.dkey, &out.approx, sizeof(out.dkey));

    int exp = explicit_exp - frac_digits;
    if (overflow) {
        // Canonicalize the wide digit string (strip leading/trailing zeros).
        std::string d = std::move(wide_digits);
        size_t lead = 0;
        while (lead + 1 < d.size() && d[lead] == '0') ++lead;
        d = d.substr(lead);
        while (d.size() > 1 && d.back() == '0') {
            d.pop_back();
            ++exp;
        }
        if (d.size() == 1 && d[0] == '0') {
            out.wide = false;
            out.mant = 0;
            out.ndig = 1;
            out.exp = 0;
            return PClass::Number;
        }
        out.wide = true;
        out.digits = std::move(d);
        out.wide_exp = exp;
        out.mant = 0;
        out.ndig = static_cast<uint8_t>(out.digits.size());
        return PClass::Number;
    }

    if (mant == 0) {
        out.mant = 0;
        out.ndig = 1;
        out.exp = 0;
        return PClass::Number;
    }
    while (mant % 10 == 0) {
        mant /= 10;
        ++exp;
    }
    out.mant = mant;
    out.exp = static_cast<int32_t>(exp);
    out.ndig = static_cast<uint8_t>(digit_count_u64(mant));
    out.wide = false;
    return PClass::Number;
}

}  // namespace mhf
