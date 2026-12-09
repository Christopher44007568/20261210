// Exact two-sample Kolmogorov-Smirnov engine.
//
// The engine never uses histograms, sampling, or quantile approximations.  It
// sorts every valid value with an exact stable-order radix sort (or std::sort
// for small inputs), merges equal coordinates as one empirical-CDF jump, and
// compares all rational CDF differences exactly with __int128.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <type_traits>
#include <vector>

namespace {

constexpr uint32_t KSDIFF_ABI_VERSION = 1;
constexpr uint32_t KSDIFF_OK = 0;
constexpr uint32_t KSDIFF_E_ARGUMENT = 1;
constexpr uint32_t KSDIFF_E_NAN = 2;
constexpr uint32_t KSDIFF_E_RANGE = 3;
constexpr uint32_t KSDIFF_EMPTY_BOTH = 10;
constexpr uint32_t KSDIFF_EMPTY_ONE = 11;

constexpr uint32_t LOCATION_NONE = 0;
constexpr uint32_t LOCATION_DOUBLE = 1;
constexpr uint32_t LOCATION_INT64 = 2;

constexpr uint32_t SORT_STD = 0;
constexpr uint32_t SORT_RADIX = 1;

struct KsdiffResult {
    uint32_t abi_version;
    uint32_t status;
    uint64_t n_a;
    uint64_t n_b;
    uint64_t best_numerator;
    uint64_t denominator;
    uint64_t positive_numerator;
    uint64_t negative_numerator;
    uint64_t count_a_at_best;
    uint64_t count_b_at_best;
    double statistic;
    double location_double;
    double positive_location_double;
    double negative_location_double;
    int64_t location_int64;
    int64_t positive_location_int64;
    int64_t negative_location_int64;
    int32_t direction;
    uint32_t location_kind;
    uint32_t sort_backend_a;
    uint32_t sort_backend_b;
    uint32_t flags;
    uint64_t reserved[4];
};

uint64_t double_sort_key(double value) {
    uint64_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    // Map IEEE-754 doubles to an unsigned key whose numeric order is the
    // ordinary real-number order.  NaNs are rejected before sorting.
    return (bits & 0x8000000000000000ULL) != 0
               ? ~bits
               : (bits ^ 0x8000000000000000ULL);
}

uint64_t int64_sort_key(int64_t value) {
    uint64_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    return bits ^ 0x8000000000000000ULL;
}

template <typename T, typename KeyFn>
void exact_sort(T* values, size_t count, KeyFn key_fn, uint32_t& backend,
                bool use_radix = true) {
    if (count < 4096 || !use_radix) {
        std::sort(values, values + count);
        backend = SORT_STD;
        return;
    }

    std::vector<T> scratch(count);
    T* source = values;
    T* destination = scratch.data();
    backend = SORT_RADIX;

    // Four stable LSD passes over 16-bit digits.  Four passes cover all 64
    // key bits and preserve duplicate values exactly.
    for (int shift = 0; shift < 64; shift += 16) {
        size_t counts[1U << 16] = {};
        for (size_t index = 0; index < count; ++index) {
            const uint64_t key = key_fn(source[index]);
            const uint32_t digit = static_cast<uint32_t>((key >> shift) & 0xFFFFU);
            ++counts[digit];
        }

        size_t positions[1U << 16];
        size_t offset = 0;
        for (size_t digit = 0; digit < (1U << 16); ++digit) {
            positions[digit] = offset;
            offset += counts[digit];
        }

        for (size_t index = 0; index < count; ++index) {
            const uint64_t key = key_fn(source[index]);
            const uint32_t digit = static_cast<uint32_t>((key >> shift) & 0xFFFFU);
            destination[positions[digit]++] = source[index];
        }

        std::swap(source, destination);
    }

    // Four passes is even, so the final ordered data is back in `values`.
}

template <typename T>
void set_location(KsdiffResult* result, T location, bool floating) {
    if (floating) {
        double value = static_cast<double>(location);
        if (value == 0.0 && std::signbit(value)) {
            value = 0.0;  // Canonicalize -0.0; it is numerically equal to 0.
        }
        result->location_double = value;
        result->location_kind = LOCATION_DOUBLE;
    } else {
        result->location_int64 = static_cast<int64_t>(location);
        result->location_kind = LOCATION_INT64;
    }
}

template <typename T>
int analyze_same_type(T* a, uint64_t na64, T* b, uint64_t nb64,
                      KsdiffResult* out, bool floating) {
    if (out == nullptr) {
        return KSDIFF_E_ARGUMENT;
    }
    const size_t na = static_cast<size_t>(na64);
    const size_t nb = static_cast<size_t>(nb64);
    if ((na != 0 && a == nullptr) || (nb != 0 && b == nullptr)) {
        return KSDIFF_E_ARGUMENT;
    }

    if (floating) {
        for (size_t i = 0; i < na; ++i) {
            if (std::isnan(static_cast<double>(a[i]))) return KSDIFF_E_NAN;
        }
        for (size_t i = 0; i < nb; ++i) {
            if (std::isnan(static_cast<double>(b[i]))) return KSDIFF_E_NAN;
        }
    }

    std::memset(out, 0, sizeof(*out));
    out->abi_version = KSDIFF_ABI_VERSION;
    out->n_a = na64;
    out->n_b = nb64;

    const bool radix_a = na >= 4096 && na * 2 <= na + nb;
    const bool radix_b = nb >= 4096 && nb * 2 <= na + nb;

    if (floating) {
        exact_sort(a, na, double_sort_key, out->sort_backend_a, radix_a);
        exact_sort(b, nb, double_sort_key, out->sort_backend_b, radix_b);
    } else {
        exact_sort(a, na, int64_sort_key, out->sort_backend_a, radix_a);
        exact_sort(b, nb, int64_sort_key, out->sort_backend_b, radix_b);
    }

    if (na == 0 && nb == 0) {
        out->status = KSDIFF_EMPTY_BOTH;
        out->statistic = 0.0;
        out->location_kind = LOCATION_NONE;
        return KSDIFF_OK;
    }

    if (na == 0 || nb == 0) {
        out->status = KSDIFF_EMPTY_ONE;
        out->statistic = 1.0;
        const T maximum = (na != 0) ? a[na - 1] : b[nb - 1];
        set_location(out, maximum, floating);
        out->direction = (na == 0) ? -1 : 1;
        out->count_a_at_best = na;
        out->count_b_at_best = nb;
        if (na == 0) {
            out->negative_numerator = 1;
            if (floating) {
                out->negative_location_double = out->location_double;
            } else {
                out->negative_location_int64 = out->location_int64;
            }
        } else {
            out->positive_numerator = 1;
            if (floating) {
                out->positive_location_double = out->location_double;
            } else {
                out->positive_location_int64 = out->location_int64;
            }
        }
        out->denominator = 1;
        out->best_numerator = 1;
        return KSDIFF_OK;
    }

    size_t i = 0;
    size_t j = 0;
    size_t count_a = 0;
    size_t count_b = 0;
    __int128 best_absolute = -1;
    __int128 best_positive = 0;
    __int128 best_negative = 0;
    T best_location{};
    T positive_location{};
    T negative_location{};
    int best_direction = 0;

    while (i < na || j < nb) {
        T coordinate;
        if (i >= na) {
            coordinate = b[j];
        } else if (j >= nb) {
            coordinate = a[i];
        } else if (a[i] < b[j]) {
            coordinate = a[i];
        } else if (b[j] < a[i]) {
            coordinate = b[j];
        } else {
            coordinate = a[i];
        }

        const size_t start_a = i;
        while (i < na && a[i] == coordinate) ++i;
        count_a += i - start_a;

        const size_t start_b = j;
        while (j < nb && b[j] == coordinate) ++j;
        count_b += j - start_b;

        const __int128 signed_numerator =
            static_cast<__int128>(count_a) * static_cast<__int128>(nb) -
            static_cast<__int128>(count_b) * static_cast<__int128>(na);
        const __int128 absolute_numerator =
            signed_numerator < 0 ? -signed_numerator : signed_numerator;

        // Strict comparison gives the smallest coordinate on exact ties,
        // independent of chunk boundaries and arrival order.
        if (absolute_numerator > best_absolute) {
            best_absolute = absolute_numerator;
            best_location = coordinate;
            best_direction =
                (signed_numerator > 0) ? 1 : (signed_numerator < 0 ? -1 : 0);
            out->count_a_at_best = static_cast<uint64_t>(count_a);
            out->count_b_at_best = static_cast<uint64_t>(count_b);
        }
        if (signed_numerator > best_positive) {
            best_positive = signed_numerator;
            positive_location = coordinate;
        }
        if (signed_numerator < -best_negative) {
            best_negative = -signed_numerator;
            negative_location = coordinate;
        }
    }

    const __int128 denominator =
        static_cast<__int128>(na) * static_cast<__int128>(nb);
    if (denominator > static_cast<__int128>(UINT64_MAX) ||
        best_absolute > static_cast<__int128>(UINT64_MAX) ||
        best_positive > static_cast<__int128>(UINT64_MAX) ||
        best_negative > static_cast<__int128>(UINT64_MAX)) {
        return KSDIFF_E_RANGE;
    }

    out->status = KSDIFF_OK;
    out->best_numerator = static_cast<uint64_t>(best_absolute);
    out->denominator = static_cast<uint64_t>(denominator);
    out->positive_numerator = static_cast<uint64_t>(best_positive);
    out->negative_numerator = static_cast<uint64_t>(best_negative);
    out->direction = best_direction;
    set_location(out, best_location, floating);
    if (floating) {
        double positive = static_cast<double>(positive_location);
        double negative = static_cast<double>(negative_location);
        if (positive == 0.0 && std::signbit(positive)) positive = 0.0;
        if (negative == 0.0 && std::signbit(negative)) negative = 0.0;
        out->positive_location_double = positive;
        out->negative_location_double = negative;
    } else {
        out->positive_location_int64 = static_cast<int64_t>(positive_location);
        out->negative_location_int64 = static_cast<int64_t>(negative_location);
    }

    const long double ratio =
        static_cast<long double>(best_absolute) /
        static_cast<long double>(denominator);
    out->statistic = static_cast<double>(ratio);
    return KSDIFF_OK;
}

constexpr uint32_t SERIES_F64 = 1;
constexpr uint32_t SERIES_I64 = 2;

struct Scalar {
    bool is_double;
    double double_value;
    int64_t int_value;
};

double canonical_zero(double value) {
    if (value == 0.0 && std::signbit(value)) return 0.0;
    return value;
}

int compare_int64_double(int64_t integer, double real) {
    if (std::isinf(real)) {
        return real > 0.0 ? -1 : 1;
    }

    const bool integer_negative = integer < 0;
    const bool real_negative = real < 0.0;
    if (integer_negative != real_negative) {
        return integer_negative ? -1 : 1;
    }

    const uint64_t absolute_integer =
        (integer == INT64_MIN)
            ? static_cast<uint64_t>(INT64_MAX) + 1ULL
            : static_cast<uint64_t>(integer < 0 ? -integer : integer);

    uint64_t bits = 0;
    std::memcpy(&bits, &real, sizeof(bits));
    const uint64_t magnitude_bits = bits & 0x7FFFFFFFFFFFFFFFULL;
    if (magnitude_bits == 0) {
        const int magnitude_cmp =
            absolute_integer == 0 ? 0 : (absolute_integer > 0 ? 1 : -1);
        return integer_negative ? -magnitude_cmp : magnitude_cmp;
    }

    const uint32_t exponent = static_cast<uint32_t>((magnitude_bits >> 52) & 0x7FFU);
    const uint64_t fraction = magnitude_bits & ((1ULL << 52) - 1U);
    uint64_t significand;
    int binary_exponent;
    if (exponent == 0) {
        significand = fraction;
        binary_exponent = -1074;
    } else {
        significand = fraction | (1ULL << 52);
        binary_exponent = static_cast<int>(exponent) - 1075;
    }

    int magnitude_cmp;
    if (binary_exponent >= 0) {
        if (binary_exponent >= 64) {
            magnitude_cmp = -1;  // double magnitude is far larger than int64
        } else {
            const __int128 double_magnitude =
                static_cast<__int128>(significand) << binary_exponent;
            const __int128 integer_magnitude =
                static_cast<__int128>(absolute_integer);
            magnitude_cmp =
                (integer_magnitude > double_magnitude) -
                (integer_magnitude < double_magnitude);
        }
    } else {
        const int shift = -binary_exponent;
        if (shift >= 64) {
            magnitude_cmp = 1;  // double magnitude is below one
        } else {
            const __int128 integer_scaled =
                static_cast<__int128>(absolute_integer) << shift;
            const __int128 double_numerator = static_cast<__int128>(significand);
            magnitude_cmp =
                (integer_scaled > double_numerator) -
                (integer_scaled < double_numerator);
        }
    }

    return integer_negative ? -magnitude_cmp : magnitude_cmp;
}

int compare_values(int64_t left, double right) {
    return compare_int64_double(left, right);
}

int compare_values(double left, int64_t right) {
    return -compare_int64_double(right, left);
}

template <typename T>
Scalar make_scalar(T value) {
    if constexpr (std::is_same_v<T, double>) {
        return Scalar{true, value, 0};
    } else {
        return Scalar{false, 0.0, static_cast<int64_t>(value)};
    }
}

bool equals_scalar(double value, const Scalar& coordinate) {
    if (coordinate.is_double) return value == coordinate.double_value;
    return compare_int64_double(coordinate.int_value, value) == 0;
}

bool equals_scalar(int64_t value, const Scalar& coordinate) {
    if (!coordinate.is_double) return value == coordinate.int_value;
    return compare_int64_double(value, coordinate.double_value) == 0;
}

void write_best_location(KsdiffResult* out, const Scalar& location) {
    if (location.is_double) {
        out->location_double = canonical_zero(location.double_value);
        out->location_kind = LOCATION_DOUBLE;
    } else {
        out->location_int64 = location.int_value;
        out->location_kind = LOCATION_INT64;
    }
}

void write_signed_location(KsdiffResult* out, const Scalar& location,
                           bool positive) {
    if (location.is_double) {
        const double value = canonical_zero(location.double_value);
        if (positive) {
            out->positive_location_double = value;
            out->reserved[0] = LOCATION_DOUBLE;
        } else {
            out->negative_location_double = value;
            out->reserved[1] = LOCATION_DOUBLE;
        }
    } else {
        if (positive) {
            out->positive_location_int64 = location.int_value;
            out->reserved[0] = LOCATION_INT64;
        } else {
            out->negative_location_int64 = location.int_value;
            out->reserved[1] = LOCATION_INT64;
        }
    }
}

void sort_series(double* values, size_t count, uint32_t& backend, bool use_radix) {
    exact_sort(values, count, double_sort_key, backend, use_radix);
}

void sort_series(int64_t* values, size_t count, uint32_t& backend, bool use_radix) {
    exact_sort(values, count, int64_sort_key, backend, use_radix);
}

template <typename TypeA, typename TypeB>
int analyze_mixed(TypeA* a, uint64_t na64, TypeB* b, uint64_t nb64,
                  KsdiffResult* out) {
    if (out == nullptr) return KSDIFF_E_ARGUMENT;
    const size_t na = static_cast<size_t>(na64);
    const size_t nb = static_cast<size_t>(nb64);
    if ((na != 0 && a == nullptr) || (nb != 0 && b == nullptr)) {
        return KSDIFF_E_ARGUMENT;
    }

    if constexpr (std::is_same_v<TypeA, double>) {
        for (size_t i = 0; i < na; ++i) {
            if (std::isnan(a[i])) return KSDIFF_E_NAN;
        }
    }
    if constexpr (std::is_same_v<TypeB, double>) {
        for (size_t i = 0; i < nb; ++i) {
            if (std::isnan(b[i])) return KSDIFF_E_NAN;
        }
    }

    std::memset(out, 0, sizeof(*out));
    out->abi_version = KSDIFF_ABI_VERSION;
    out->n_a = na64;
    out->n_b = nb64;
    const bool radix_a = na >= 4096 && na * 2 <= na + nb;
    const bool radix_b = nb >= 4096 && nb * 2 <= na + nb;
    sort_series(a, na, out->sort_backend_a, radix_a);
    sort_series(b, nb, out->sort_backend_b, radix_b);

    if (na == 0 && nb == 0) {
        out->status = KSDIFF_EMPTY_BOTH;
        out->statistic = 0.0;
        out->location_kind = LOCATION_NONE;
        return KSDIFF_OK;
    }

    if (na == 0 || nb == 0) {
        out->status = KSDIFF_EMPTY_ONE;
        out->statistic = 1.0;
        const Scalar maximum =
            (na != 0) ? make_scalar(a[na - 1]) : make_scalar(b[nb - 1]);
        write_best_location(out, maximum);
        out->direction = (na == 0) ? -1 : 1;
        out->count_a_at_best = na;
        out->count_b_at_best = nb;
        if (na == 0) {
            out->negative_numerator = 1;
            write_signed_location(out, maximum, false);
        } else {
            out->positive_numerator = 1;
            write_signed_location(out, maximum, true);
        }
        out->denominator = 1;
        out->best_numerator = 1;
        return KSDIFF_OK;
    }

    size_t i = 0;
    size_t j = 0;
    size_t count_a = 0;
    size_t count_b = 0;
    __int128 best_absolute = -1;
    __int128 best_positive = 0;
    __int128 best_negative = 0;
    Scalar best_location{false, 0.0, 0};
    Scalar positive_location{false, 0.0, 0};
    Scalar negative_location{false, 0.0, 0};
    int best_direction = 0;

    while (i < na || j < nb) {
        Scalar coordinate{false, 0.0, 0};
        if (i >= na) {
            coordinate = make_scalar(b[j]);
        } else if (j >= nb) {
            coordinate = make_scalar(a[i]);
        } else {
            const int comparison = compare_values(a[i], b[j]);
            coordinate = (comparison <= 0) ? make_scalar(a[i]) : make_scalar(b[j]);
        }

        const size_t start_a = i;
        while (i < na && equals_scalar(a[i], coordinate)) ++i;
        count_a += i - start_a;

        const size_t start_b = j;
        while (j < nb && equals_scalar(b[j], coordinate)) ++j;
        count_b += j - start_b;

        const __int128 signed_numerator =
            static_cast<__int128>(count_a) * static_cast<__int128>(nb) -
            static_cast<__int128>(count_b) * static_cast<__int128>(na);
        const __int128 absolute_numerator =
            signed_numerator < 0 ? -signed_numerator : signed_numerator;

        if (absolute_numerator > best_absolute) {
            best_absolute = absolute_numerator;
            best_location = coordinate;
            best_direction =
                (signed_numerator > 0) ? 1 : (signed_numerator < 0 ? -1 : 0);
            out->count_a_at_best = static_cast<uint64_t>(count_a);
            out->count_b_at_best = static_cast<uint64_t>(count_b);
        }
        if (signed_numerator > best_positive) {
            best_positive = signed_numerator;
            positive_location = coordinate;
        }
        if (signed_numerator < -best_negative) {
            best_negative = -signed_numerator;
            negative_location = coordinate;
        }
    }

    const __int128 denominator =
        static_cast<__int128>(na) * static_cast<__int128>(nb);
    if (denominator > static_cast<__int128>(UINT64_MAX) ||
        best_absolute > static_cast<__int128>(UINT64_MAX) ||
        best_positive > static_cast<__int128>(UINT64_MAX) ||
        best_negative > static_cast<__int128>(UINT64_MAX)) {
        return KSDIFF_E_RANGE;
    }

    out->status = KSDIFF_OK;
    out->best_numerator = static_cast<uint64_t>(best_absolute);
    out->denominator = static_cast<uint64_t>(denominator);
    out->positive_numerator = static_cast<uint64_t>(best_positive);
    out->negative_numerator = static_cast<uint64_t>(best_negative);
    out->direction = best_direction;
    write_best_location(out, best_location);
    if (best_positive > 0) write_signed_location(out, positive_location, true);
    if (best_negative > 0) write_signed_location(out, negative_location, false);

    const long double ratio =
        static_cast<long double>(best_absolute) /
        static_cast<long double>(denominator);
    out->statistic = static_cast<double>(ratio);
    return KSDIFF_OK;
}

}  // namespace

#if defined(__GNUC__) || defined(__clang__)
#define KSDIFF_API __attribute__((visibility("default")))
#else
#define KSDIFF_API
#endif

extern "C" KSDIFF_API int ksdiff_analyze_f64(double* a, uint64_t na,
                                             double* b, uint64_t nb,
                                             KsdiffResult* result) {
    return analyze_same_type<double>(a, na, b, nb, result, true);
}

extern "C" KSDIFF_API int ksdiff_analyze_i64(int64_t* a, uint64_t na,
                                              int64_t* b, uint64_t nb,
                                              KsdiffResult* result) {
    return analyze_same_type<int64_t>(a, na, b, nb, result, false);
}

extern "C" KSDIFF_API int ksdiff_analyze_mixed(int type_a, void* a,
                                               uint64_t na, int type_b,
                                               void* b, uint64_t nb,
                                               KsdiffResult* result) {
    if (result == nullptr) return KSDIFF_E_ARGUMENT;
    if (type_a == SERIES_F64 && type_b == SERIES_F64) {
        return analyze_same_type<double>(static_cast<double*>(a), na,
                                         static_cast<double*>(b), nb, result, true);
    }
    if (type_a == SERIES_I64 && type_b == SERIES_I64) {
        return analyze_same_type<int64_t>(static_cast<int64_t*>(a), na,
                                          static_cast<int64_t*>(b), nb, result, false);
    }
    if (type_a == SERIES_F64 && type_b == SERIES_I64) {
        return analyze_mixed<double, int64_t>(
            static_cast<double*>(a), na, static_cast<int64_t*>(b), nb, result);
    }
    if (type_a == SERIES_I64 && type_b == SERIES_F64) {
        return analyze_mixed<int64_t, double>(
            static_cast<int64_t*>(a), na, static_cast<double*>(b), nb, result);
    }
    return KSDIFF_E_ARGUMENT;
}

extern "C" KSDIFF_API const char* ksdiff_version(void) { return "1.0.0"; }

extern "C" KSDIFF_API int ksdiff_compact_f64_missing(double* values,
                                                     uint64_t count,
                                                     uint64_t* valid_count,
                                                     uint64_t* missing_count) {
    if (values == nullptr && count != 0) return KSDIFF_E_ARGUMENT;
    if (valid_count == nullptr || missing_count == nullptr) return KSDIFF_E_ARGUMENT;

    size_t write = 0;
    uint64_t missing = 0;
    for (uint64_t index = 0; index < count; ++index) {
        if (std::isnan(values[index])) {
            ++missing;
        } else {
            values[write++] = values[index];
        }
    }
    *valid_count = static_cast<uint64_t>(write);
    *missing_count = missing;
    return KSDIFF_OK;
}
