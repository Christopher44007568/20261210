// Benchmark: batch order selection vs. full-sort-then-index baseline.
//
//   ./benchmark --n 100000000 --type i32 --threads 0
//
// Measures selection time, baseline (std::sort of the whole array) time,
// speedup, and peak RSS relative to the input array size. Selection results
// are verified against the sorted array (value + tie range) and, when the
// baseline is disabled, against an exact counting pass.

#include <orderstat/select.hpp>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

static double now_s() {
  return std::chrono::duration<double>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}

static long peak_rss_bytes() {
  std::ifstream f("/proc/self/status");
  std::string line;
  while (std::getline(f, line)) {
    if (line.compare(0, 6, "VmHWM:") == 0) {
      long kb = 0;
      std::sscanf(line.c_str(), "VmHWM: %ld kB", &kb);
      return kb * 1024;
    }
  }
  return -1;
}

static std::uint64_t xs64(std::uint64_t& s) {
  s ^= s << 13;
  s ^= s >> 7;
  s ^= s << 17;
  return s;
}

template <typename T>
static int run(std::size_t n, unsigned threads, bool baseline) {
  std::printf("== n=%zu, type=%zu-byte, threads=%s ==\n", n, sizeof(T),
              threads == 0 ? "auto" : std::to_string(threads).c_str());

  double t0 = now_s();
  std::vector<T> data(n);
  std::uint64_t seed = 0x9e3779b97f4a7c15ULL;
  for (std::size_t i = 0; i < n; ++i) data[i] = static_cast<T>(xs64(seed));
  double t_gen = now_s() - t0;
  std::printf("generate: %.2f s\n", t_gen);

  const std::size_t ranks[] = {0, n / 4, n / 2, (3 * n) / 4, n - 1};
  const std::size_t num_ranks = sizeof(ranks) / sizeof(ranks[0]);

  orderstat::options opt;
  opt.num_threads = threads;

  double t1 = now_s();
  auto res = orderstat::select_orders(data.data(), n, ranks, num_ranks, opt);
  double t_sel = now_s() - t1;

  long hwm = peak_rss_bytes();
  double input_bytes = static_cast<double>(n) * sizeof(T);
  double mem_ratio = hwm > 0 ? hwm / input_bytes : -1.0;

  // Repeat call: identical results (statelessness) and steady timing.
  t1 = now_s();
  auto res2 = orderstat::select_orders(data.data(), n, ranks, num_ranks, opt);
  double t_sel2 = now_s() - t1;
  bool repeat_ok = res.size() == res2.size();
  for (std::size_t i = 0; repeat_ok && i < res.size(); ++i)
    repeat_ok = res[i].value == res2[i].value &&
                res[i].ties.first == res2[i].ties.first &&
                res[i].ties.last == res2[i].ties.last;

  std::printf("select:  %.3f s (repeat %.3f s, identical=%s)\n", t_sel, t_sel2,
              repeat_ok ? "yes" : "NO");
  if (hwm > 0)
    std::printf("peak RSS: %.2f GiB = %.3fx input array (limit 1.200x)\n",
                hwm / 1073741824.0, mem_ratio);

  bool ok = repeat_ok;
  double t_sort = -1.0;
  if (baseline) {
    // Baseline: full sort (in place; selection results already recorded),
    // then direct indexing. Also serves as the correctness reference.
    t1 = now_s();
    std::sort(data.begin(), data.end());
    t_sort = now_s() - t1;
    std::printf("sort+pick baseline: %.3f s\n", t_sort);
    for (std::size_t i = 0; i < num_ranks; ++i) {
      T v = data[ranks[i]];
      std::size_t lo = static_cast<std::size_t>(
          std::lower_bound(data.begin(), data.end(), v) - data.begin());
      std::size_t hi = static_cast<std::size_t>(
          std::upper_bound(data.begin(), data.end(), v) - data.begin());
      bool good = res[i].value == v && res[i].ties.first == lo &&
                  res[i].ties.last == hi - 1;
      if (!good) {
        ok = false;
        std::printf("MISMATCH rank=%zu got value=%lld ties=[%zu,%zu] want "
                    "value=%lld ties=[%zu,%zu]\n",
                    ranks[i], (long long)res[i].value, res[i].ties.first,
                    res[i].ties.last, (long long)v, lo, hi - 1);
      }
    }
    std::printf("speedup vs full sort: %.1fx (target >= 4x)\n",
                t_sort / t_sel);
  } else {
    // Exact counting reference: for each result value v, ties must be
    // [count(<v), count(<=v)-1] and must cover the requested rank.
    for (std::size_t i = 0; i < num_ranks; ++i) {
      T v = res[i].value;
      std::uint64_t less = 0, eq = 0;
      for (std::size_t j = 0; j < n; ++j) {
        less += data[j] < v;
        eq += data[j] == v;
      }
      bool good = res[i].ties.first == less &&
                  res[i].ties.last == less + eq - 1 &&
                  less <= ranks[i] && ranks[i] < less + eq;
      if (!good) {
        ok = false;
        std::printf("MISMATCH rank=%zu value=%lld ties=[%zu,%zu] count says "
                    "[%llu,%llu]\n",
                    ranks[i], (long long)v, res[i].ties.first,
                    res[i].ties.last, (unsigned long long)less,
                    (unsigned long long)(less + eq - 1));
      }
    }
  }

  bool mem_ok = mem_ratio < 0 || mem_ratio <= 1.2;
  bool speed_ok = t_sort < 0 || t_sort / t_sel >= 4.0;
  std::printf("verdict: correctness=%s memory=%s speed=%s\n\n",
              ok ? "PASS" : "FAIL", mem_ok ? "PASS" : "FAIL",
              baseline ? (speed_ok ? "PASS" : "FAIL") : "n/a");
  return (ok && mem_ok && speed_ok) ? 0 : 1;
}

int main(int argc, char** argv) {
  std::size_t n = 100000000;
  std::string type = "i32";
  unsigned threads = 0;
  bool baseline = true;
  for (int i = 1; i < argc; ++i) {
    std::string a = argv[i];
    if (a == "--n" && i + 1 < argc) n = std::strtoull(argv[++i], nullptr, 10);
    else if (a == "--type" && i + 1 < argc) type = argv[++i];
    else if (a == "--threads" && i + 1 < argc)
      threads = std::strtoul(argv[++i], nullptr, 10);
    else if (a == "--no-baseline") baseline = false;
    else {
      std::fprintf(stderr, "unknown arg: %s\n", a.c_str());
      return 2;
    }
  }

  if (type == "i32") return run<std::int32_t>(n, threads, baseline);
  if (type == "u32") return run<std::uint32_t>(n, threads, baseline);
  if (type == "i64") return run<std::int64_t>(n, threads, baseline);
  if (type == "u64") return run<std::uint64_t>(n, threads, baseline);
  std::fprintf(stderr, "unknown type: %s\n", type.c_str());
  return 2;
}
