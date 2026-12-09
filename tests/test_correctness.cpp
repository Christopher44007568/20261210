// Correctness tests: every result (value + full tie range) is checked against
// a sort-then-index reference. Covers duplicates, extremes, empty input,
// out-of-range requests, input immutability and call-to-call statelessness.

#include <orderstat/select.hpp>

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <random>
#include <string>
#include <vector>

static int g_failures = 0;
static int g_checks = 0;

#define CHECK(cond)                                                     \
  do {                                                                  \
    ++g_checks;                                                         \
    if (!(cond)) {                                                      \
      ++g_failures;                                                     \
      std::cerr << "FAIL " << __FILE__ << ":" << __LINE__ << ": "       \
                << #cond << std::endl;                                  \
    }                                                                   \
  } while (0)

template <typename T>
static std::vector<orderstat::order_result<T>> ref_select(
    std::vector<T> data, const std::vector<std::size_t>& ranks) {
  std::sort(data.begin(), data.end());
  std::vector<orderstat::order_result<T>> out;
  out.reserve(ranks.size());
  for (std::size_t r : ranks) {
    T v = data[r];
    std::size_t lo = static_cast<std::size_t>(
        std::lower_bound(data.begin(), data.end(), v) - data.begin());
    std::size_t hi = static_cast<std::size_t>(
        std::upper_bound(data.begin(), data.end(), v) - data.begin());
    out.push_back({v, {lo, hi - 1}});
  }
  return out;
}

template <typename T>
static std::uint64_t fnv_hash(const std::vector<T>& v) {
  std::uint64_t h = 1469598103934665603ULL;
  const unsigned char* p =
      reinterpret_cast<const unsigned char*>(v.data());
  std::size_t bytes = v.size() * sizeof(T);
  for (std::size_t i = 0; i < bytes; ++i) {
    h ^= p[i];
    h *= 1099511628211ULL;
  }
  return h;
}

template <typename T>
static bool same_results(const std::vector<orderstat::order_result<T>>& a,
                         const std::vector<orderstat::order_result<T>>& b) {
  if (a.size() != b.size()) return false;
  for (std::size_t i = 0; i < a.size(); ++i)
    if (a[i].value != b[i].value || a[i].ties.first != b[i].ties.first ||
        a[i].ties.last != b[i].ties.last)
      return false;
  return true;
}

// Runs the batch selection twice (different thread counts) plus a single-rank
// call, verifies against the reference, and checks the input is untouched.
template <typename T>
static void run_case(const std::vector<T>& data,
                     const std::vector<std::size_t>& ranks, int line) {
  std::uint64_t before = fnv_hash(data);

  orderstat::options opt_auto;  // 0 => hardware concurrency
  orderstat::options opt_one;
  opt_one.num_threads = 1;
  orderstat::options opt_three;
  opt_three.num_threads = 3;

  auto got1 = orderstat::select_orders(data, ranks, opt_auto);
  auto got2 = orderstat::select_orders(data, ranks, opt_one);
  auto got3 = orderstat::select_orders(data, ranks, opt_three);
  auto ref = ref_select(data, ranks);

  if (!same_results(got1, ref) || !same_results(got2, ref) ||
      !same_results(got3, ref)) {
    ++g_checks;
    ++g_failures;
    std::cerr << "FAIL case at line " << line << " (n=" << data.size()
              << ", ranks=" << ranks.size() << ", sizeof(T)=" << sizeof(T)
              << ")" << std::endl;
    for (std::size_t i = 0; i < got1.size() && i < 5; ++i) {
      if (got1[i].value != ref[i].value ||
          got1[i].ties.first != ref[i].ties.first ||
          got1[i].ties.last != ref[i].ties.last) {
        std::cerr << "  rank=" << ranks[i] << " got value="
                  << (long long)got1[i].value << " ties=["
                  << got1[i].ties.first << "," << got1[i].ties.last
                  << "] want value=" << (long long)ref[i].value << " ties=["
                  << ref[i].ties.first << "," << ref[i].ties.last << "]"
                  << std::endl;
      }
    }
  } else {
    ++g_checks;
  }

  // Single-rank API agrees with the batch API.
  if (!ranks.empty()) {
    auto single = orderstat::select_order(data, ranks.front(), opt_auto);
    CHECK(single.value == ref.front().value &&
          single.ties.first == ref.front().ties.first &&
          single.ties.last == ref.front().ties.last);
  }

  // Input not modified, no residual state: repeat call gives identical output.
  CHECK(fnv_hash(data) == before);
  auto got4 = orderstat::select_orders(data, ranks, opt_auto);
  CHECK(same_results(got4, got1));
}

template <typename T>
static void random_cases(std::mt19937_64& rng) {
  const std::size_t sizes[] = {1,  2,   3,   5,    17,   100,
                               999, 2047, 2049, 5000, 100000};
  for (std::size_t n : sizes) {
    for (int mode = 0; mode < 4; ++mode) {
      std::vector<T> data(n);
      for (std::size_t i = 0; i < n; ++i) {
        switch (mode) {
          case 0:  // full-range uniform
            data[i] = static_cast<T>(rng());
            break;
          case 1:  // heavy duplicates
            data[i] = static_cast<T>(rng() % 4);
            break;
          case 2:  // extremes mixed with zero
            switch (rng() % 4) {
              case 0: data[i] = std::numeric_limits<T>::min(); break;
              case 1: data[i] = std::numeric_limits<T>::max(); break;
              case 2: data[i] = T(0); break;
              default: data[i] = static_cast<T>(rng()); break;
            }
            break;
          default:  // clustered around a large-magnitude value
            data[i] = static_cast<T>(std::numeric_limits<T>::min() +
                                     static_cast<T>(rng() % 1000));
            break;
        }
      }
      std::vector<std::size_t> ranks = {0, n / 4, n / 2, (3 * n) / 4, n - 1,
                                        n / 2};
      for (int k = 0; k < 4; ++k) ranks.push_back(rng() % n);
      run_case(data, ranks, __LINE__);
    }
  }
}

static void test_errors() {
  std::vector<std::int32_t> empty;
  std::vector<std::int32_t> some = {5, 1, 4};

  // Empty ranks is always fine, even on empty input.
  CHECK(orderstat::select_orders(empty, {}).empty());
  CHECK(orderstat::select_orders(some, {}).empty());

  // Empty input with any rank -> out_of_range.
  bool threw = false;
  try {
    orderstat::select_order(empty, 0);
  } catch (const std::out_of_range&) {
    threw = true;
  }
  CHECK(threw);

  // rank == n and huge rank -> out_of_range.
  threw = false;
  try {
    orderstat::select_order(some, some.size());
  } catch (const std::out_of_range&) {
    threw = true;
  }
  CHECK(threw);

  threw = false;
  try {
    orderstat::select_order(some, std::size_t(-1));
  } catch (const std::out_of_range&) {
    threw = true;
  }
  CHECK(threw);

  // Null data with n > 0 -> invalid_argument.
  threw = false;
  try {
    orderstat::select_order(static_cast<const std::int32_t*>(nullptr), 3, 0);
  } catch (const std::invalid_argument&) {
    threw = true;
  }
  CHECK(threw);
}

static void test_special() {
  // Single element.
  run_case(std::vector<std::int32_t>{-42}, {0}, __LINE__);

  // All elements identical (large enough to hit the radix path).
  run_case(std::vector<std::int64_t>(300000, -7),
           {0, 1, 149999, 299999}, __LINE__);

  // Two distinct values, alternating.
  {
    std::vector<std::int32_t> data(200001);
    for (std::size_t i = 0; i < data.size(); ++i)
      data[i] = static_cast<std::int32_t>(i % 2);
    run_case(data, {0, 99999, 100000, 100001, 200000}, __LINE__);
  }

  // Only type extremes.
  {
    std::vector<std::int64_t> data;
    for (int i = 0; i < 50000; ++i) {
      data.push_back(std::numeric_limits<std::int64_t>::min());
      data.push_back(std::numeric_limits<std::int64_t>::max());
    }
    run_case(data, {0, 49999, 50000, 99999}, __LINE__);
  }

  // Batch of every rank: values must reproduce the sorted array.
  {
    std::mt19937_64 rng(12345);
    std::vector<std::int32_t> data(3000);
    for (auto& x : data) x = static_cast<std::int32_t>(rng() % 7);
    std::vector<std::size_t> ranks(data.size());
    for (std::size_t i = 0; i < ranks.size(); ++i) ranks[i] = i;
    auto got = orderstat::select_orders(data, ranks);
    auto sorted = data;
    std::sort(sorted.begin(), sorted.end());
    bool ok = got.size() == sorted.size();
    for (std::size_t i = 0; ok && i < sorted.size(); ++i)
      ok = got[i].value == sorted[i] && got[i].ties.first <= i &&
           i <= got[i].ties.last;
    CHECK(ok);
  }
}

static void test_large() {
  std::mt19937_64 rng(987654321);

  // Heavy duplicates at scale.
  {
    std::vector<std::int32_t> data(5000000);
    for (auto& x : data) x = static_cast<std::int32_t>(rng() % 10);
    run_case(data, {0, 1, 2500000, 4999998, 4999999}, __LINE__);
  }

  // Full-range int64 at scale.
  {
    std::vector<std::int64_t> data(2000000);
    for (auto& x : data) x = static_cast<std::int64_t>(rng());
    run_case(data, {0, 7, 999999, 1999999}, __LINE__);
  }

  // Interleaved repeated calls with different rank sets: statelessness.
  {
    std::vector<std::int32_t> data(1000000);
    for (auto& x : data) x = static_cast<std::int32_t>(rng() % 1000);
    std::uint64_t before = fnv_hash(data);
    auto a1 = orderstat::select_orders(data, {0, 500000});
    auto b1 = orderstat::select_orders(data, {999999, 1});
    auto a2 = orderstat::select_orders(data, {0, 500000});
    auto b2 = orderstat::select_orders(data, {999999, 1});
    CHECK(same_results(a1, a2));
    CHECK(same_results(b1, b2));
    CHECK(fnv_hash(data) == before);
    CHECK(same_results(a1, ref_select(data, {0, 500000})));
    CHECK(same_results(b1, ref_select(data, {999999, 1})));
  }
}

int main() {
  test_errors();
  test_special();

  std::mt19937_64 rng(20261210);
  random_cases<std::int32_t>(rng);
  random_cases<std::uint32_t>(rng);
  random_cases<std::int64_t>(rng);
  random_cases<std::uint64_t>(rng);
  random_cases<std::int16_t>(rng);

  test_large();

  std::cout << (g_failures == 0 ? "ALL TESTS PASSED" : "TESTS FAILED")
            << " (" << (g_checks - g_failures) << "/" << g_checks
            << " checks)" << std::endl;
  return g_failures == 0 ? 0 : 1;
}
