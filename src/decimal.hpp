#pragma once

// Exact decimal-rational handling for p-values and the FDR budget.
//
// Every input token is a finite decimal text (possibly with an explicit
// exponent).  A Decimal represents the exact value
//
//     value = digits_integer * 10^exp
//
// where `digits` is the canonical, leading- and trailing-zero-free digit
// string (the single digit "0" for zero).  All ordering and boundary
// decisions in the engine use these exact integers; binary64 is only used
// as a conservative fast screen in the BH scan.

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <string_view>

namespace mhf {

struct Decimal {
    std::string digits = "0";
    int exp = 0;

    bool is_zero() const { return digits == "0"; }
};

inline std::string trim_ws(std::string_view s) {
    size_t b = 0;
    size_t e = s.size();
    while (b < e && (s[b] == ' ' || s[b] == '\t' || s[b] == '\r' || s[b] == '\n')) ++b;
    while (e > b && (s[e - 1] == ' ' || s[e - 1] == '\t' || s[e - 1] == '\r' || s[e - 1] == '\n')) --e;
    return std::string(s.substr(b, e - b));
}

inline std::string lower_ascii(std::string_view s) {
    std::string out(s);
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c + ('a' - 'A'));
    }
    return out;
}

enum class PTokenKind { Number, Missing, NonFinite, Unparsable };

struct ParsedP {
    PTokenKind kind = PTokenKind::Unparsable;
    Decimal dec;
    bool negative = false;
    double approx = 0.0;
    std::string reason;
};

// Classify and parse one raw p-value token.  Missing/non-finite markers are
// recognised case-insensitively; numeric tokens are parsed exactly.
inline ParsedP parse_p_token(std::string_view raw) {
    ParsedP out;
    std::string t = trim_ws(raw);
    if (t.empty()) {
        out.kind = PTokenKind::Missing;
        out.reason = "missing_empty";
        return out;
    }
    std::string low = lower_ascii(t);

    if (low == "na" || low == "n/a" || low == "n.a." || low == "n.a" ||
        low == "null" || low == "none" || low == "nil" || low == "missing" ||
        low == "missing_value" || low == "unknown" || low == "?" || low == ".") {
        out.kind = PTokenKind::Missing;
        out.reason = "missing_marker:" + low;
        return out;
    }
    if (low == "nan" || low == "+nan" || low == "-nan" || low == "nan()") {
        out.kind = PTokenKind::NonFinite;
        out.reason = "nan";
        return out;
    }
    if (low == "inf" || low == "+inf" || low == "-inf" ||
        low == "infinity" || low == "+infinity" || low == "-infinity") {
        out.kind = PTokenKind::NonFinite;
        out.reason = "infinity";
        return out;
    }

    size_t i = 0;
    if (t[i] == '+' || t[i] == '-') {
        out.negative = (t[i] == '-');
        ++i;
    }

    std::string mant;
    int frac_digits = 0;
    bool seen_digit = false;
    bool seen_dot = false;
    while (i < t.size()) {
        char c = t[i];
        if (c >= '0' && c <= '9') {
            mant.push_back(c);
            seen_digit = true;
            if (seen_dot) ++frac_digits;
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
            if (e > 1000000) e = 1000000;  // saturation; absurd exponents stay harmless
            exp_digit = true;
            ++i;
        }
        if (!exp_digit) {
            out.kind = PTokenKind::Unparsable;
            out.reason = "bad_exponent";
            return out;
        }
        explicit_exp = sign * e;
    }

    if (i != t.size() || !seen_digit || mant.empty()) {
        out.kind = PTokenKind::Unparsable;
        out.reason = "unparsable_number";
        return out;
    }

    // Strip leading zeros (numeric value unchanged, exponent unchanged).
    size_t lead = 0;
    while (lead + 1 < mant.size() && mant[lead] == '0') ++lead;
    std::string digits = mant.substr(lead);

    int exp = explicit_exp - frac_digits;

    // Strip trailing zeros: D -> D/10 and exp -> exp+1, value unchanged.
    while (digits.size() > 1 && digits.back() == '0') {
        digits.pop_back();
        ++exp;
    }
    if (digits.size() == 1 && digits[0] == '0') {
        digits = "0";
        exp = 0;
    }

    out.dec.digits = std::move(digits);
    out.dec.exp = exp;
    out.kind = PTokenKind::Number;
    // strtod stops at the first non-numeric byte; the token is a view into a
    // NUL-terminated file buffer or a small owned string, so this is safe.
    out.approx = std::strtod(t.c_str(), nullptr);
    return out;
}

// Exact three-way comparison of two non-negative Decimal values.
// Returns -1 if a < b, 0 if equal, 1 if a > b.  Allocation-free: it only
// inspects digit strings and exponents.
inline int cmp_decimal(const Decimal& a, const Decimal& b) {
    if (a.is_zero() || b.is_zero()) {
        if (a.is_zero() && b.is_zero()) return 0;
        return a.is_zero() ? -1 : 1;
    }
    long long lead_a = static_cast<long long>(a.exp) + static_cast<long long>(a.digits.size()) - 1;
    long long lead_b = static_cast<long long>(b.exp) + static_cast<long long>(b.digits.size()) - 1;
    if (lead_a != lead_b) return lead_a < lead_b ? -1 : 1;

    const std::string& x = a.digits;
    const std::string& y = b.digits;
    size_t common = std::min(x.size(), y.size());
    int prefix = std::memcmp(x.data(), y.data(), common);
    if (prefix != 0) return prefix < 0 ? -1 : 1;
    if (x.size() == y.size()) return 0;
    if (x.size() < y.size()) {
        // x is aligned with trailing implicit zeros; compare them to y's tail.
        for (size_t k = x.size(); k < y.size(); ++k) {
            if (y[k] != '0') return -1;
        }
        return 0;
    }
    for (size_t k = y.size(); k < x.size(); ++k) {
        if (x[k] != '0') return 1;
    }
    return 0;
}

// Exact canonical scientific text with every significant digit retained,
// e.g. Decimal{ "12345678901234567", -316 } -> "1.2345678901234567e-300".
inline std::string decimal_scientific(const Decimal& d) {
    if (d.is_zero()) return "0";
    std::string out;
    out.reserve(d.digits.size() + 16);
    out.push_back(d.digits[0]);
    if (d.digits.size() > 1) {
        out.push_back('.');
        out.append(d.digits, 1, std::string::npos);
    }
    long long leading_exp = static_cast<long long>(d.exp) + static_cast<long long>(d.digits.size()) - 1;
    out.push_back('e');
    if (leading_exp >= 0) out.push_back('+');
    out += std::to_string(leading_exp);
    return out;
}

// Exact plain decimal expansion (no exponent).  Falls back to scientific
// notation when the expansion would be unreasonably long.
inline std::string decimal_plain(const Decimal& d) {
    if (d.is_zero()) return "0";
    long long shift = -static_cast<long long>(d.exp);  // zeros after the digits
    long long len = static_cast<long long>(d.digits.size());
    long long out_len = std::max<long long>(len, 0) + std::max<long long>(shift, 0) + 2;
    if (out_len > 4096) return decimal_scientific(d);
    std::string out;
    out.reserve(static_cast<size_t>(out_len));
    if (d.exp >= 0) {
        out += d.digits;
        out.append(static_cast<size_t>(d.exp), '0');
        return out;
    }
    if (shift < len) {
        out.append(d.digits, 0, static_cast<size_t>(len - shift));
        out.push_back('.');
        out.append(d.digits, static_cast<size_t>(len - shift), std::string::npos);
    } else if (shift == len) {
        out = "0.";
        out += d.digits;
    } else {
        out = "0.";
        out.append(static_cast<size_t>(shift - len), '0');
        out += d.digits;
    }
    return out;
}

}  // namespace mhf
