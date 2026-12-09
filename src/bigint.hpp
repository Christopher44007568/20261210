#pragma once

// Minimal exact unsigned big integer used only for the BH boundary test
//
//     p_(i) <= q * i / m   <=>   Dp * m * 10^(ep-e) <= Dq * i * 10^(eq-e)
//
// Operands are small decimal rationals (typically <= a few dozen digits),
// so a base-2^64 limb vector with schoolbook multiplication is plenty.

#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace mhf {

struct BigUInt {
    std::vector<uint64_t> limb;  // little-endian; normalized (no high zero limbs)

    BigUInt() : limb(1, 0) {}

    explicit BigUInt(const std::string& decimal) {
        limb.reserve(4);
        limb.push_back(0);
        for (char c : decimal) {
            if (c < '0' || c > '9') continue;
            mul_small(10);
            add_small(static_cast<uint64_t>(c - '0'));
        }
        trim();
    }

    void trim() {
        while (limb.size() > 1 && limb.back() == 0) limb.pop_back();
        if (limb.empty()) limb.push_back(0);
    }

    void add_small(uint64_t x) {
        uint64_t carry = x;
        for (size_t k = 0; k < limb.size() && carry; ++k) {
            __uint128_t cur = static_cast<__uint128_t>(limb[k]) + carry;
            limb[k] = static_cast<uint64_t>(cur);
            carry = static_cast<uint64_t>(cur >> 64);
        }
        if (carry) limb.push_back(carry);
    }

    void mul_small(uint64_t x) {
        if (x == 0) {
            limb.assign(1, 0);
            return;
        }
        uint64_t carry = 0;
        for (uint64_t& v : limb) {
            __uint128_t cur = static_cast<__uint128_t>(v) * x + carry;
            v = static_cast<uint64_t>(cur);
            carry = static_cast<uint64_t>(cur >> 64);
        }
        if (carry) limb.push_back(carry);
    }

    void mul(const BigUInt& o) {
        if (is_zero() || o.is_zero()) {
            limb.assign(1, 0);
            return;
        }
        std::vector<uint64_t> out(limb.size() + o.limb.size(), 0);
        for (size_t i = 0; i < limb.size(); ++i) {
            uint64_t carry = 0;
            for (size_t j = 0; j < o.limb.size(); ++j) {
                __uint128_t cur =
                    static_cast<__uint128_t>(out[i + j]) +
                    static_cast<__uint128_t>(limb[i]) * o.limb[j] + carry;
                out[i + j] = static_cast<uint64_t>(cur);
                carry = static_cast<uint64_t>(cur >> 64);
            }
            size_t k = i + o.limb.size();
            while (carry != 0 && k < out.size()) {
                __uint128_t cur = static_cast<__uint128_t>(out[k]) + carry;
                out[k] = static_cast<uint64_t>(cur);
                carry = static_cast<uint64_t>(cur >> 64);
                ++k;
            }
        }
        limb.swap(out);
        trim();
    }

    bool is_zero() const { return limb.size() == 1 && limb[0] == 0; }

    static int compare(const BigUInt& a, const BigUInt& b) {
        if (a.limb.size() != b.limb.size()) return a.limb.size() < b.limb.size() ? -1 : 1;
        for (size_t k = a.limb.size(); k-- > 0;) {
            if (a.limb[k] != b.limb[k]) return a.limb[k] < b.limb[k] ? -1 : 1;
        }
        return 0;
    }

    std::string to_decimal() const {
        if (is_zero()) return "0";
        BigUInt tmp = *this;
        std::vector<uint32_t> chunks;
        while (!tmp.is_zero()) {
            uint64_t rem = 0;
            for (size_t k = tmp.limb.size(); k-- > 0;) {
                __uint128_t cur = (static_cast<__uint128_t>(rem) << 64) | tmp.limb[k];
                tmp.limb[k] = static_cast<uint64_t>(cur / 1000000000ULL);
                rem = static_cast<uint64_t>(cur % 1000000000ULL);
            }
            tmp.trim();
            chunks.push_back(static_cast<uint32_t>(rem));
        }
        std::string out = std::to_string(chunks.back());
        for (size_t ci = chunks.size() - 1; ci-- > 0;) {
            std::string chunk = std::to_string(chunks[ci]);
            out.append(9 - chunk.size(), '0');
            out += chunk;
        }
        return out;
    }
};

// Table of 10^k as BigUInt for fast exact alignment in the BH test.
struct Pow10Table {
    std::vector<BigUInt> pow10;
    explicit Pow10Table(size_t max_k = 4096) {
        pow10.reserve(max_k + 1);
        pow10.emplace_back(std::string("1"));
        for (size_t k = 1; k <= max_k; ++k) {
            pow10.push_back(pow10.back());
            pow10.back().mul_small(10);
        }
    }

    const BigUInt& get(long long k) const {
        if (k >= 0 && static_cast<size_t>(k) < pow10.size()) return pow10[static_cast<size_t>(k)];
        static BigUInt extra;  // unreachable for realistic tokens; kept simple
        extra = BigUInt("1");
        for (long long j = 0; j < k; ++j) extra.mul_small(10);
        return extra;
    }
};

}  // namespace mhf
