#include "stable_partition/stable_partition.hpp"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <memory>
#include <random>
#include <string>
#include <vector>

using stable_partition::Options;
using stable_partition::PartitionPredicateError;
using stable_partition::Report;
using stable_partition::Status;

namespace {

int g_failures = 0;
int g_checks = 0;

#define CHECK(condition)                                                                          \
    do {                                                                                         \
        ++g_checks;                                                                              \
        if (!(condition)) {                                                                      \
            ++g_failures;                                                                        \
            std::cerr << "CHECK failed: " #condition " at " << __FILE__ << ':' << __LINE__       \
                      << '\n';                                                                   \
        }                                                                                        \
    } while (false)

struct Record {
    std::uint64_t id = 0;
    std::uint64_t key = 0;
    std::string tag;
};

struct WideRecord {
    std::uint64_t id = 0;
    std::uint64_t key = 0;
    unsigned char payload[128]{};
};

struct MoveOnlyRecord {
    std::unique_ptr<int> value;
    std::uint64_t id = 0;

    MoveOnlyRecord() : value(std::make_unique<int>(0)) {}
    MoveOnlyRecord(int initial_value, std::uint64_t record_id)
        : value(std::make_unique<int>(initial_value)), id(record_id) {}

    ~MoveOnlyRecord() = default;
    MoveOnlyRecord(const MoveOnlyRecord&) = delete;
    MoveOnlyRecord& operator=(const MoveOnlyRecord&) = delete;
    MoveOnlyRecord(MoveOnlyRecord&&) noexcept = default;
    MoveOnlyRecord& operator=(MoveOnlyRecord&&) noexcept = default;
};

std::uint64_t lcg_next(std::uint64_t& state) {
    state += 0x9e3779b97f4a7c15ULL;
    std::uint64_t z = state;
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

bool sample_predicate(const Record& record) {
    return record.key % 3 != 1;
}

void verify_record_sequence(const std::vector<Record>& actual,
                            const std::vector<Record>& expected) {
    CHECK(actual.size() == expected.size());
    const std::size_t count = std::min(actual.size(), expected.size());
    for (std::size_t i = 0; i < count; ++i) {
        CHECK(actual[i].id == expected[i].id);
        CHECK(actual[i].key == expected[i].key);
        CHECK(actual[i].tag == expected[i].tag);
    }
}

void test_empty_and_single() {
    std::vector<Record> empty;
    Report empty_report = stable_partition::stable_partition_parallel(empty, sample_predicate);
    CHECK(empty_report.ok());
    CHECK(empty_report.true_count == 0);
    CHECK(empty_report.false_count == 0);
    CHECK(empty_report.metrics.blocks == 0);
    CHECK(empty_report.metrics.worker_threads == 0);

    std::vector<Record> one_true = {{1, 0, "true"}};
    Report one_true_report = stable_partition::stable_partition_parallel(
        one_true, [](const Record&) { return true; }, Options{1, 4096});
    CHECK(one_true_report.ok());
    CHECK(one_true_report.true_count == 1);
    CHECK(one_true_report.false_count == 0);
    CHECK(one_true[0].id == 1);

    std::vector<Record> one_false = {{2, 1, "false"}};
    Report one_false_report = stable_partition::stable_partition_parallel(
        one_false, [](const Record&) { return false; }, Options{1, 4096});
    CHECK(one_false_report.ok());
    CHECK(one_false_report.true_count == 0);
    CHECK(one_false_report.false_count == 1);
    CHECK(one_false[0].id == 2);
}

void test_stable_differential() {
    const std::size_t boundary_sizes[] = {0, 1, 2, 31, 32, 33, 63, 64, 65,
                                           127, 128, 129, 4095, 4096, 4097,
                                           100003};
    const unsigned thread_counts[] = {1, 2, 16};
    const std::size_t block_sizes[] = {64, 4096, 100000};

    std::uint64_t seed = 0x1337;
    for (int seed_index = 0; seed_index < 8; ++seed_index) {
        std::uint64_t rng = seed + static_cast<std::uint64_t>(seed_index) * 0x100000001b3ULL;
        for (std::size_t n : boundary_sizes) {
            if (n > 100003 && seed_index != 0) {
                continue;
            }
            std::vector<Record> original(n);
            for (std::size_t i = 0; i < n; ++i) {
                original[i].id = i;
                original[i].key = lcg_next(rng) % 17;
                original[i].tag = "tag-" + std::to_string(lcg_next(rng) % 97);
            }

            std::vector<Record> expected = original;
            const auto expected_boundary =
                std::stable_partition(expected.begin(), expected.end(), sample_predicate);
            const std::size_t expected_true =
                static_cast<std::size_t>(expected_boundary - expected.begin());

            for (unsigned threads : thread_counts) {
                for (std::size_t block_size : block_sizes) {
                    std::vector<Record> actual = original;
                    Options options{threads, block_size};
                    Report report =
                        stable_partition::stable_partition_parallel(actual, sample_predicate, options);
                    if (!report.ok()) {
                        CHECK(false);
                        std::cerr << "unexpected predicate error seed=" << seed_index
                                  << " n=" << n << " threads=" << threads << '\n';
                        continue;
                    }
                    CHECK(report.true_count == expected_true);
                    CHECK(report.false_count == n - expected_true);
                    CHECK(report.metrics.worker_threads <= threads);
                    verify_record_sequence(actual, expected);
                }
            }
        }
    }
}

void test_empty_and_duplicate_records() {
    std::vector<std::string> strings = {"", "alpha", "", "beta", "", "gamma", ""};
    const std::vector<std::string> expected_strings = {"alpha", "beta", "gamma", "", "", "", ""};
    Report string_report = stable_partition::stable_partition_parallel(
        strings, [](const std::string& value) { return !value.empty(); });
    CHECK(string_report.ok());
    CHECK(string_report.true_count == 3);
    CHECK(string_report.false_count == 4);
    CHECK(strings == expected_strings);

    struct EmptyRecord {};
    std::vector<EmptyRecord> empty_records(1000);
    Report empty_record_report = stable_partition::stable_partition_parallel(
        empty_records, [](const EmptyRecord&) { return true; }, Options{8, 64});
    CHECK(empty_record_report.ok());
    CHECK(empty_record_report.true_count == 1000);
    CHECK(empty_record_report.false_count == 0);

    constexpr std::size_t duplicate_count = 10000;
    std::vector<Record> duplicate_keys(duplicate_count);
    for (std::size_t i = 0; i < duplicate_count; ++i) {
        duplicate_keys[i] = {i, 42, "duplicate-key"};
    }
    Report duplicate_report = stable_partition::stable_partition_parallel(
        duplicate_keys, [](const Record& record) { return record.key == 42; },
        Options{16, 4096});
    CHECK(duplicate_report.ok());
    CHECK(duplicate_report.true_count == duplicate_count);
    CHECK(duplicate_report.false_count == 0);
    for (std::size_t i = 0; i < duplicate_count; ++i) {
        CHECK(duplicate_keys[i].id == i);
        CHECK(duplicate_keys[i].key == 42);
        CHECK(duplicate_keys[i].tag == "duplicate-key");
    }

    std::vector<Record> exact_duplicates(500, Record{7, 9, "same"});
    Report exact_report = stable_partition::stable_partition_parallel(
        exact_duplicates, [](const Record&) { return true; }, Options{4, 64});
    CHECK(exact_report.ok());
    CHECK(exact_report.true_count == 500);
    CHECK(exact_duplicates.size() == 500);
    for (const Record& record : exact_duplicates) {
        CHECK(record.id == 7);
        CHECK(record.key == 9);
        CHECK(record.tag == "same");
    }
}

void test_predicate_error_positions() {
    constexpr std::size_t n = 20007;
    std::vector<Record> original(n);
    for (std::size_t i = 0; i < n; ++i) {
        original[i] = {i, i % 7, "error-case"};
    }

    const std::size_t throw_positions[] = {0, 1, 63, 64, 65, 4095, 4096, 4097,
                                           12345, n - 1};
    for (std::size_t position : throw_positions) {
        std::vector<Record> work = original;
        auto throwing_predicate = [position](const Record& record) -> bool {
            if (record.id == position) {
                throw std::runtime_error("predicate failure at record " +
                                         std::to_string(record.id));
            }
            return record.key % 2 == 0;
        };

        Report report = stable_partition::stable_partition_parallel(
            work, throwing_predicate, Options{16, 4096});
        CHECK(report.status == Status::PredicateError);
        CHECK(report.error.has_value());
        if (report.error) {
            CHECK(report.error->index == position);
            CHECK(report.error->message.find("predicate failure") != std::string::npos);
        }

        verify_record_sequence(work, original);

        bool caught = false;
        std::size_t caught_index = 999999;
        try {
            stable_partition::stable_partition_strict(work, throwing_predicate,
                                                      Options{16, 4096});
        } catch (const PartitionPredicateError& error) {
            caught = true;
            caught_index = error.index();
        } catch (...) {
            CHECK(false);
        }
        CHECK(caught);
        CHECK(caught_index == position);
        verify_record_sequence(work, original);
    }

    std::vector<Record> multiple_errors = original;
    auto multiple_throwing = [](const Record& record) -> bool {
        if (record.id == 100 || record.id == 5000) {
            throw std::runtime_error("multiple predicate failures");
        }
        return record.key % 2 == 0;
    };
    Report multiple_report = stable_partition::stable_partition_parallel(
        multiple_errors, multiple_throwing, Options{16, 4096});
    CHECK(multiple_report.status == Status::PredicateError);
    CHECK(multiple_report.error.has_value());
    if (multiple_report.error) {
        CHECK(multiple_report.error->index == 100);
        CHECK(multiple_report.error->error_count >= 1);
    }
    verify_record_sequence(multiple_errors, original);
}

void test_large_tail_and_random_order() {
    constexpr std::size_t n = 250007;
    std::uint64_t rng = 0xabcdef1234567890ULL;
    std::vector<Record> original(n);
    for (std::size_t i = 0; i < n; ++i) {
        original[i] = {i, lcg_next(rng) % 1000, "tail-" + std::to_string(i % 13)};
    }
    std::vector<Record> expected = original;
    std::stable_partition(expected.begin(), expected.end(), sample_predicate);

    std::vector<Record> actual = original;
    Report report = stable_partition::stable_partition_parallel(
        actual, sample_predicate, Options{16, 100000});
    CHECK(report.ok());
    CHECK(report.metrics.blocks == 3);
    CHECK(report.metrics.worker_threads == 3);
    verify_record_sequence(actual, expected);

    std::size_t true_in_original = 0;
    for (const Record& record : original) {
        true_in_original += static_cast<std::size_t>(sample_predicate(record));
    }
    CHECK(report.true_count == true_in_original);
    CHECK(report.false_count == n - true_in_original);
}

void test_ownership_and_move_only() {
    constexpr std::size_t pointer_count = 5000;
    std::vector<std::shared_ptr<int>> pointers;
    pointers.reserve(pointer_count);
    for (std::size_t i = 0; i < pointer_count; ++i) {
        pointers.push_back(std::make_shared<int>(static_cast<int>(i)));
    }
    Report pointer_report = stable_partition::stable_partition_parallel(
        pointers, [](const std::shared_ptr<int>& pointer) { return *pointer % 2 == 0; },
        Options{16, 4096});
    CHECK(pointer_report.ok());
    CHECK(pointer_report.true_count == pointer_count / 2);
    CHECK(pointer_report.false_count == pointer_count - pointer_count / 2);

    std::vector<int> observed_values;
    observed_values.reserve(pointer_count);
    for (const std::shared_ptr<int>& pointer : pointers) {
        CHECK(pointer != nullptr);
        CHECK(pointer.use_count() == 1);
        observed_values.push_back(*pointer);
    }
    std::vector<int> expected_values;
    expected_values.reserve(pointer_count);
    for (std::size_t i = 0; i < pointer_count; ++i) {
        if (i % 2 == 0) {
            expected_values.push_back(static_cast<int>(i));
        }
    }
    for (std::size_t i = 0; i < pointer_count; ++i) {
        if (i % 2 != 0) {
            expected_values.push_back(static_cast<int>(i));
        }
    }
    CHECK(observed_values == expected_values);

    constexpr std::size_t move_count = 1000;
    std::vector<MoveOnlyRecord> move_records;
    move_records.reserve(move_count);
    for (std::size_t i = 0; i < move_count; ++i) {
        move_records.emplace_back(static_cast<int>(i), i);
    }
    Report move_report = stable_partition::stable_partition_parallel(
        move_records, [](const MoveOnlyRecord& record) { return record.id % 2 == 0; },
        Options{8, 64});
    CHECK(move_report.ok());
    CHECK(move_report.true_count == move_count / 2);
    for (std::size_t position = 0; position < move_count; ++position) {
        const std::size_t expected_id =
            position < move_count / 2 ? position * 2 : (position - move_count / 2) * 2 + 1;
        CHECK(move_records[position].id == expected_id);
        CHECK(*move_records[position].value == static_cast<int>(expected_id));
    }
}

void test_memory_budget() {
    constexpr std::size_t int_count = 1'000'000;
    std::vector<int> integers(int_count);
    for (std::size_t i = 0; i < int_count; ++i) {
        integers[i] = static_cast<int>(i % 1000);
    }
    Report int_report = stable_partition::stable_partition_parallel(
        integers, [](int value) { return value % 2 == 0; }, Options{12, 4096});
    CHECK(int_report.ok());
    CHECK(int_report.metrics.record_storage_bytes == int_count * sizeof(int));
    CHECK(int_report.metrics.temporary_record_bytes == int_count * sizeof(int));
    CHECK(int_report.metrics.auxiliary_ratio <= 1.2);
    CHECK(int_report.metrics.working_memory_ratio < 0.1);

    constexpr std::size_t wide_count = 200000;
    std::vector<WideRecord> wide_records(wide_count);
    for (std::size_t i = 0; i < wide_count; ++i) {
        wide_records[i].id = i;
        wide_records[i].key = i % 37;
        std::fill(std::begin(wide_records[i].payload), std::end(wide_records[i].payload),
                 static_cast<unsigned char>(i & 0xff));
    }
    Report wide_report = stable_partition::stable_partition_parallel(
        wide_records, [](const WideRecord& record) { return record.key % 2 == 0; },
        Options{12, 4096});
    CHECK(wide_report.ok());
    CHECK(wide_report.metrics.record_storage_bytes == wide_count * sizeof(WideRecord));
    CHECK(wide_report.metrics.auxiliary_ratio <= 1.2);
    CHECK(wide_report.metrics.working_memory_ratio < 0.05);
}

void test_repeated_calls_are_independent() {
    std::vector<Record> records;
    for (std::size_t i = 0; i < 5000; ++i) {
        records.push_back({i, i % 5, "repeat"});
    }
    const std::vector<Record> original = records;

    for (int iteration = 0; iteration < 10; ++iteration) {
        std::vector<Record> work = original;
        const bool even_key = (iteration % 2 == 0);
        auto predicate = [even_key](const Record& record) {
            return even_key ? record.key % 2 == 0 : record.key % 2 != 0;
        };
        Report report =
            stable_partition::stable_partition_parallel(work, predicate, Options{0, 128});
        CHECK(report.ok());

        std::vector<Record> expected = original;
        std::stable_partition(expected.begin(), expected.end(), predicate);
        verify_record_sequence(work, expected);
    }
}

}  // namespace

int main() {
    test_empty_and_single();
    test_stable_differential();
    test_empty_and_duplicate_records();
    test_predicate_error_positions();
    test_large_tail_and_random_order();
    test_ownership_and_move_only();
    test_memory_budget();
    test_repeated_calls_are_independent();

    std::cout << "stable_partition checks=" << g_checks << " failures=" << g_failures << '\n';
    if (g_failures != 0) {
        return 1;
    }
    std::cout << "ALL STABLE PARTITION TESTS PASSED\n";
    return 0;
}
