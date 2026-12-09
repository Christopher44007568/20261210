#include "segmented_scan/c_api.h"
#include "segmented_scan/segmented_scan.hpp"

#include <cmath>
#include <cstring>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

namespace {

using namespace segmented_scan;

int g_failures = 0;
int g_checks = 0;

void check(bool condition, const std::string& message, const char* file, int line) {
    ++g_checks;
    if (!condition) {
        ++g_failures;
        std::cerr << "FAIL " << file << ':' << line << ": " << message << '\n';
    }
}

#define EXPECT_TRUE(condition) \
    check(static_cast<bool>(condition), #condition, __FILE__, __LINE__)

#define EXPECT_EQ(actual, expected) \
    check((actual) == (expected), \
          std::string("expected ") + #actual + " == " + #expected, \
          __FILE__, __LINE__)

template <class Type>
void expect_bit_vector(const std::vector<Type>& actual,
                        const std::vector<Type>& expected,
                        const std::string& label) {
    check(actual.size() == expected.size(),
          label + ": size mismatch", __FILE__, __LINE__);
    const std::size_t count = std::min(actual.size(), expected.size());
    for (std::size_t index = 0; index < count; ++index) {
        if (!detail::bitwise_equal(actual[index], expected[index])) {
            std::cerr << "FAIL bit mismatch at " << index << " in " << label << '\n';
            ++g_failures;
        }
        ++g_checks;
    }
}

std::vector<std::size_t> make_offsets(const std::vector<std::size_t>& lengths) {
    std::vector<std::size_t> offsets(lengths.size() + 1, 0);
    for (std::size_t index = 0; index < lengths.size(); ++index) {
        offsets[index + 1] = offsets[index] + lengths[index];
    }
    return offsets;
}

std::uint64_t splitmix64(std::uint64_t& state) {
    state += 0x9e3779b97f4a7c15ULL;
    std::uint64_t value = state;
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
    return value ^ (value >> 31);
}

template <class Type>
Type random_value(std::uint64_t& state) {
    const std::uint64_t random = splitmix64(state);
    if constexpr (std::is_floating_point_v<Type>) {
        const double unit = static_cast<double>(random >> 11) /
                            static_cast<double>(1ULL << 53);
        return static_cast<Type>(unit * 2.0 - 1.0);
    } else if constexpr (sizeof(Type) == 1) {
        Type value;
        const unsigned char bits = static_cast<unsigned char>(random);
        std::memcpy(&value, &bits, sizeof(value));
        return value;
    } else if constexpr (sizeof(Type) == 2) {
        Type value;
        const std::uint16_t bits = static_cast<std::uint16_t>(random);
        std::memcpy(&value, &bits, sizeof(value));
        return value;
    } else if constexpr (sizeof(Type) == 4) {
        Type value;
        const std::uint32_t bits = static_cast<std::uint32_t>(random);
        std::memcpy(&value, &bits, sizeof(value));
        return value;
    } else {
        Type value;
        const std::uint64_t bits = random;
        std::memcpy(&value, &bits, sizeof(value));
        return value;
    }
}

std::vector<std::size_t> random_lengths(std::size_t total,
                                       std::size_t segment_count,
                                       std::uint64_t& state) {
    std::vector<std::size_t> lengths(segment_count, 0);
    std::size_t remaining = total;
    for (std::size_t segment = 0; segment + 1 < segment_count; ++segment) {
        const std::size_t remaining_segments = segment_count - segment;
        const std::size_t average = remaining / remaining_segments;
        const std::size_t upper =
            std::min(remaining, average * 4 + (splitmix64(state) % 64));
        lengths[segment] = splitmix64(state) % (upper + 1);
        remaining -= lengths[segment];
    }
    lengths.back() = remaining;
    return lengths;
}

template <class Type>
std::vector<Type> reference_scan(const std::vector<Type>& values,
                                 const std::vector<std::size_t>& offsets) {
    std::vector<Type> result(values.size());
    scan_segments_reference(values.data(), result.data(), values.size(),
                            offsets.data(), offsets.size());
    return result;
}

template <class Type>
std::vector<Type> fast_scan(const std::vector<Type>& values,
                           const std::vector<std::size_t>& offsets,
                           unsigned threads) {
    std::vector<Type> result(values.size());
    ScanOptions options;
    options.thread_count = threads;
    options.parallel = true;
    scan_segments(values.data(), result.data(), values.size(),
                  offsets.data(), offsets.size(), options);
    return result;
}

template <class Type>
void test_random_differential(const char* type_name) {
    std::uint64_t state = 0x123456789abcdef0ULL ^ static_cast<std::uint64_t>(
                              reinterpret_cast<std::uintptr_t>(&state));
    const std::vector<std::size_t> segment_choices = {
        1, 2, 3, 5, 8, 13, 37, 129, 257};

    for (int trial = 0; trial < 24; ++trial) {
        const std::size_t total = 37 + splitmix64(state) % 20000;
        const std::size_t segment_count =
            segment_choices[splitmix64(state) % segment_choices.size()];
        const std::vector<std::size_t> lengths =
            random_lengths(total, segment_count, state);
        const std::vector<std::size_t> offsets = make_offsets(lengths);
        std::vector<Type> values(total);
        for (Type& value : values) {
            value = random_value<Type>(state);
        }

        const std::vector<Type> expected = reference_scan(values, offsets);
        for (const unsigned threads : {1u, 2u, 4u, 16u, 0u}) {
            const std::vector<Type> actual = fast_scan(values, offsets, threads);
            expect_bit_vector(actual, expected,
                              std::string(type_name) + " trial " +
                                  std::to_string(trial) + " threads " +
                                  std::to_string(threads));
        }
    }
}

void test_empty_and_arbitrary_lengths() {
    {
        const std::vector<std::size_t> offsets = {0, 0};
        std::vector<int> values;
        std::vector<int> output;
        ScanReport report = scan_segments<int>(
            values.data(), output.data(), 0, offsets.data(), offsets.size());
        EXPECT_EQ(report.segment_count, 1u);
        EXPECT_EQ(report.empty_segment_count, 1u);
    }

    {
        const std::vector<std::size_t> lengths = {0, 0, 0};
        const std::vector<std::size_t> offsets = make_offsets(lengths);
        const std::vector<int> values;
        const std::vector<int> expected;
        const std::vector<int> actual =
            segmented_cumulative_scan(values, lengths);
        expect_bit_vector(actual, expected, "all-empty high-level scan");
        EXPECT_EQ(offsets.back(), 0u);
    }

    const std::vector<std::size_t> lengths = {
        0, 1, 0, 2, 0, 3, 0, 7, 8, 15, 16, 31, 32, 63, 64,
        65, 127, 128, 129, 255, 256, 257, 4095, 4096, 4097, 0};
    const std::vector<std::size_t> offsets = make_offsets(lengths);
    const std::size_t total = offsets.back();
    std::vector<int32_t> values(total);
    std::uint64_t state = 777;
    for (int32_t& value : values) {
        value = random_value<int32_t>(state);
    }
    const std::vector<int32_t> expected = reference_scan(values, offsets);
    const std::vector<int32_t> actual = fast_scan(values, offsets, 8);
    expect_bit_vector(actual, expected, "fixed arbitrary and block-boundary lengths");
}

void test_integer_boundaries() {
    {
        const std::vector<int32_t> values = {
            std::numeric_limits<int32_t>::max(), 1,
            std::numeric_limits<int32_t>::max(),
            std::numeric_limits<int32_t>::max(),
            -1,
            std::numeric_limits<int32_t>::min(), -1};
        const std::vector<std::size_t> lengths = {1, 1, 2, 1, 2};
        const std::vector<int32_t> actual =
            segmented_cumulative_scan(values, lengths);
        const std::vector<int32_t> expected = {
            std::numeric_limits<int32_t>::max(),
            1,
            std::numeric_limits<int32_t>::max(),
            static_cast<int32_t>(-2),
            -1,
            std::numeric_limits<int32_t>::min(),
            std::numeric_limits<int32_t>::max()};
        expect_bit_vector(actual, expected, "int32 wrapping at every boundary");
    }

    {
        const std::vector<uint32_t> values = {
            std::numeric_limits<uint32_t>::max(), 1,
            std::numeric_limits<uint32_t>::max(),
            std::numeric_limits<uint32_t>::max()};
        const std::vector<std::size_t> lengths = {2, 2};
        const std::vector<uint32_t> actual =
            segmented_cumulative_scan(values, lengths, ScanOptions{4, true});
        const std::vector<uint32_t> expected = {
            std::numeric_limits<uint32_t>::max(),
            0,
            std::numeric_limits<uint32_t>::max(),
            std::numeric_limits<uint32_t>::max() - 1};
        expect_bit_vector(actual, expected, "uint32 wrap without saturation");
    }

    {
        const std::vector<int64_t> values = {
            std::numeric_limits<int64_t>::max(), 1,
            std::numeric_limits<int64_t>::min(), -1};
        const std::vector<std::size_t> lengths = {2, 2};
        const std::vector<int64_t> actual = segmented_cumulative_scan(values, lengths);
        const std::vector<int64_t> expected = {
            std::numeric_limits<int64_t>::max(),
            std::numeric_limits<int64_t>::min(),
            std::numeric_limits<int64_t>::min(),
            std::numeric_limits<int64_t>::max()};
        expect_bit_vector(actual, expected, "int64 extreme boundaries reset by segments");
    }

    {
        const std::vector<uint64_t> values = {
            std::numeric_limits<uint64_t>::max(), 1,
            std::numeric_limits<uint64_t>::max(),
            std::numeric_limits<uint64_t>::max()};
        const std::vector<std::size_t> lengths = {2, 2};
        const std::vector<uint64_t> actual = segmented_cumulative_scan(values, lengths);
        const std::vector<uint64_t> expected = {
            std::numeric_limits<uint64_t>::max(), 0,
            std::numeric_limits<uint64_t>::max(),
            std::numeric_limits<uint64_t>::max() - 1};
        expect_bit_vector(actual, expected, "uint64 wrap");
    }

    {
        const std::vector<int8_t> values = {127, 1, -128, -1};
        const std::vector<std::size_t> lengths = {2, 2};
        const std::vector<int8_t> actual = segmented_cumulative_scan(values, lengths);
        const std::vector<int8_t> expected = {
            static_cast<int8_t>(127), static_cast<int8_t>(-128),
            static_cast<int8_t>(-128), static_cast<int8_t>(127)};
        expect_bit_vector(actual, expected, "int8 boundary wrap");
    }

    {
        const std::vector<uint8_t> values = {255, 1, 255, 255};
        const std::vector<std::size_t> lengths = {2, 2};
        const std::vector<uint8_t> actual = segmented_cumulative_scan(values, lengths);
        const std::vector<uint8_t> expected = {255, 0, 255, 254};
        expect_bit_vector(actual, expected, "uint8 boundary wrap");
    }
}

void test_nonfinite_floats_and_reset() {
    constexpr double infinity = std::numeric_limits<double>::infinity();

    std::uint64_t nan_bits = 0x7ff8000000000123ULL;
    double payload_nan;
    std::memcpy(&payload_nan, &nan_bits, sizeof(payload_nan));

    const std::vector<double> values = {
        infinity, -infinity,
        1.0, 2.0, 3.0,
        payload_nan, 4.0,
        -0.0, 0.0};
    const std::vector<std::size_t> lengths = {2, 3, 2, 2};
    const std::vector<double> actual = segmented_cumulative_scan(
        values, lengths, ScanOptions{8, true});

    EXPECT_TRUE(detail::bitwise_equal(actual[0], infinity));
    EXPECT_TRUE(std::isnan(actual[1]));
    EXPECT_EQ(actual[2], 1.0);
    EXPECT_EQ(actual[3], 3.0);
    EXPECT_EQ(actual[4], 6.0);
    EXPECT_TRUE(std::isnan(actual[5]));
    EXPECT_TRUE(std::isnan(actual[6]));
    EXPECT_EQ(actual[7], 0.0);
    EXPECT_EQ(actual[8], 0.0);

    const std::vector<double> reference =
        reference_scan(values, make_offsets(lengths));
    expect_bit_vector(actual, reference, "non-finite differential scan");

    SegmentedScanRunner runner(ScanOptions{4, true});
    const std::vector<double> first_batch = {infinity, -infinity};
    const std::vector<double> first = runner.run(first_batch, {2});
    EXPECT_TRUE(std::isnan(first[1]));

    const std::vector<double> second_batch = {1.0, 2.0, 3.0};
    const std::vector<double> second = runner.run(second_batch, {3});
    EXPECT_EQ(second[0], 1.0);
    EXPECT_EQ(second[1], 3.0);
    EXPECT_EQ(second[2], 6.0);
    runner.reset();

    const std::vector<float> float_values = {
        std::numeric_limits<float>::infinity(),
        -std::numeric_limits<float>::infinity(),
        2.0f, 3.0f};
    const std::vector<std::size_t> float_lengths = {2, 2};
    const std::vector<float> float_actual =
        segmented_cumulative_scan(float_values, float_lengths);
    EXPECT_TRUE(std::isinf(float_actual[0]) && float_actual[0] > 0.0f);
    EXPECT_TRUE(std::isnan(float_actual[1]));
    EXPECT_EQ(float_actual[2], 2.0f);
    EXPECT_EQ(float_actual[3], 5.0f);
}

void test_consecutive_batches() {
    SegmentedScanRunner runner(ScanOptions{0, true});
    std::uint64_t state = 0xabcdef1234567890ULL;
    for (int batch = 0; batch < 120; ++batch) {
        const std::size_t total = 1 + splitmix64(state) % 5000;
        const std::size_t segments = 1 + splitmix64(state) % 40;
        const std::vector<std::size_t> lengths = random_lengths(total, segments, state);
        std::vector<int64_t> values(total);
        for (int64_t& value : values) {
            value = random_value<int64_t>(state);
        }
        const std::vector<int64_t> expected =
            reference_scan(values, make_offsets(lengths));
        const std::vector<int64_t> actual = runner.run(values, lengths);
        expect_bit_vector(actual, expected, "consecutive batch " + std::to_string(batch));
    }
}

void test_c_api_and_validation() {
    const int32_t input[] = {1, 2, 10, 20, 30};
    int32_t output[5] = {};
    const std::size_t offsets[] = {0, 2, 5};
    const ss_status_t status = ss_scan_segments(
        SS_INT32, input, output, 5, offsets, 3, 4);
    EXPECT_EQ(status, SS_OK);
    const int32_t expected[] = {1, 3, 10, 30, 60};
    EXPECT_TRUE(std::memcmp(output, expected, sizeof(expected)) == 0);

    const float float_input[] = {1.5f, 2.5f, 4.0f};
    float float_output[3] = {};
    const std::size_t float_offsets[] = {0, 1, 3};
    EXPECT_EQ(ss_scan_segments(SS_FLOAT32, float_input, float_output, 3,
                               float_offsets, 3, 1),
              SS_OK);
    EXPECT_EQ(float_output[0], 1.5f);
    EXPECT_EQ(float_output[1], 2.5f);
    EXPECT_EQ(float_output[2], 6.5f);

    EXPECT_EQ(ss_scan_segments(SS_INT32, nullptr, output, 5, offsets, 3, 1),
              SS_INVALID_ARGUMENT);
    EXPECT_TRUE(ss_last_error() != nullptr && std::string(ss_last_error()).size() > 0);
    EXPECT_EQ(ss_scan_segments(static_cast<ss_dtype_t>(99), input, output, 5,
                               offsets, 3, 1),
              SS_UNSUPPORTED_TYPE);

    bool threw = false;
    try {
        const std::vector<int> values = {1, 2};
        segmented_cumulative_scan(values, {1, 1, 1});
    } catch (const ScanError&) {
        threw = true;
    }
    EXPECT_TRUE(threw);
}

void test_workspace_budget_report() {
    constexpr std::size_t count = 1 << 20;
    constexpr std::size_t segment_count = 257;
    std::vector<int32_t> input(count);
    std::vector<int32_t> output(count);
    std::vector<std::size_t> offsets(segment_count + 1);
    for (std::size_t index = 0; index <= segment_count; ++index) {
        offsets[index] = count * index / segment_count;
    }
    ScanReport report = scan_segments<int32_t>(
        input.data(), output.data(), count, offsets.data(), offsets.size(),
        ScanOptions{8, true});
    EXPECT_EQ(report.threads_used, 8u);
    const std::size_t io_bytes = count * sizeof(int32_t) * 2;
    EXPECT_TRUE(report.explicit_workspace_bytes * 100 < 30 * io_bytes);
}

}  // namespace

int main() {
    test_empty_and_arbitrary_lengths();
    test_integer_boundaries();
    test_nonfinite_floats_and_reset();
    test_random_differential<int8_t>("int8");
    test_random_differential<uint8_t>("uint8");
    test_random_differential<int16_t>("int16");
    test_random_differential<uint16_t>("uint16");
    test_random_differential<int32_t>("int32");
    test_random_differential<uint32_t>("uint32");
    test_random_differential<int64_t>("int64");
    test_random_differential<uint64_t>("uint64");
    test_random_differential<float>("float");
    test_random_differential<double>("double");
    test_consecutive_batches();
    test_c_api_and_validation();
    test_workspace_budget_report();

    std::cout << "Segmented scan checks: " << g_checks << ", failures: "
              << g_failures << '\n';
    return g_failures == 0 ? 0 : 1;
}
