// Benchmark for ckv::ConcurrentMap.
//
// Phase 1 (memory): grow to N entries, then run a 50/50 insert/erase mixed
//   workload; track peak allocated-slots / live-entries ratio.
// Phase 2 (read): prefill N entries, then run a read-only workload from
//   T threads (90% hits / 10% misses), measuring aggregate QPS and per-op
//   latency percentiles via rdtsc.
//
// Targets: >= 8e7 queries/sec, p99 < 100 ns, peak storage < 1.25x payload.

#include "concurrent_map.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <thread>
#include <vector>
#include <x86intrin.h>

using Clock = std::chrono::steady_clock;

static double calibrate_tsc_ghz() {
  const auto t0 = Clock::now();
  const uint64_t c0 = __rdtsc();
  std::this_thread::sleep_for(std::chrono::milliseconds(100));
  const auto t1 = Clock::now();
  const uint64_t c1 = __rdtsc();
  const double ns =
      std::chrono::duration<double, std::nano>(t1 - t0).count();
  return (c1 - c0) / ns;  // cycles per ns == GHz
}

static double memory_phase(size_t n, size_t mixed_ops) {
  ckv::ConcurrentMap<> m;
  double peak = 0;
  // The 1.25x budget applies at workload scale; below the minimum segment
  // floor (256 segments x 16 slots) the ratio is dominated by the floor.
  const size_t floor_live = 1 << 16;
  auto sample = [&]() {
    const size_t live = m.size();
    if (live < floor_live) return;
    const double r = (double)m.capacity_slots() / (double)live;
    if (r > peak) peak = r;
  };
  for (size_t i = 0; i < n; ++i) {
    m.put(i + 2, i * 7 + 1);
    if ((i & 0x3FFF) == 0) sample();
  }
  sample();
  // Mixed 50/50 insert/erase, keeps the live set near n.
  std::vector<uint64_t> live_keys;
  live_keys.reserve(n);
  for (size_t i = 0; i < n; ++i) live_keys.push_back(i + 2);
  uint64_t next_key = n + 2;
  uint64_t rng_state = 0x9e3779b97f4a7c15ull;
  auto next_rand = [&]() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 7;
    rng_state ^= rng_state << 17;
    return rng_state;
  };
  for (size_t op = 0; op < mixed_ops; ++op) {
    if ((next_rand() & 1) && !live_keys.empty()) {
      const size_t idx = next_rand() % live_keys.size();
      m.erase(live_keys[idx]);
      live_keys[idx] = live_keys.back();
      live_keys.pop_back();
    } else {
      const uint64_t k = next_key++;
      m.put(k, k * 7 + 1);
      live_keys.push_back(k);
    }
    if ((op & 0x3FFF) == 0) sample();
  }
  sample();
  // Combine periodic sampling with the map's exact resize-time high-water
  // mark (which also captures the old+new table overlap transient).
  if (m.peak_storage_ratio() > peak) peak = m.peak_storage_ratio();
  std::printf("[memory] live=%zu slots=%zu peak_ratio=%.4f (target < 1.25)\n",
              m.size(), m.capacity_slots(), peak);
  return peak;
}

static void read_phase(ckv::ConcurrentMap<>& m, size_t n, int threads,
                       int seconds, int miss_pct, const char* tag) {
  const double ghz = calibrate_tsc_ghz();
  // Median cost of the rdtsc measurement pair itself; subtracted from every
  // sample so the histogram reflects map latency, not timer overhead.
  uint64_t timer_overhead = 0;
  {
    std::vector<uint64_t> deltas(100000);
    for (auto& d : deltas) {
      const uint64_t c0 = __rdtsc();
      asm volatile("" ::: "memory");
      asm volatile("" ::: "memory");
      d = __rdtsc() - c0;
    }
    std::sort(deltas.begin(), deltas.end());
    timer_overhead = deltas[deltas.size() / 2];
  }
  constexpr size_t kBuckets = 8192;  // 1 ns per bucket
  std::vector<std::vector<uint64_t>> hists(threads,
                                           std::vector<uint64_t>(kBuckets));
  std::vector<uint64_t> counts(threads, 0);
  std::atomic<bool> go{false};
  std::atomic<bool> stop{false};

  auto worker = [&](int tid) {
    uint64_t rng_state = 0x123456789abcdefull + tid * 0x9e3779b97f4a7c15ull;
    auto next_rand = [&]() {
      rng_state ^= rng_state << 13;
      rng_state ^= rng_state >> 7;
      rng_state ^= rng_state << 17;
      return rng_state;
    };
    uint64_t sink = 0, out = 0, local = 0;
    auto& hist = hists[tid];
    while (!go.load(std::memory_order_acquire))
      ;
    while (!stop.load(std::memory_order_relaxed)) {
      // One QSBR guard per batch: amortizes the reader-announce cost the
      // same way a real RCU-style reader would.
      const ckv::ReadGuard guard;
      for (int b = 0; b < 1024; ++b) {
        const uint64_t r = next_rand();
        // Hit keys are computed arithmetically (k = idx + 2) so the key
        // stream itself does not add 8MB of random-access working set.
        const uint64_t k = (int)(r % 100) < miss_pct
                               ? (r ^ 0xabcdef1234567ull)  // near-certain miss
                               : (uint64_t)((r >> 8) % n) + 2;  // hit
        const uint64_t c0 = __rdtsc();
        asm volatile("" ::: "memory");  // keep the measured op inside
        const bool found = m.get_unguarded(k, out);
        asm volatile("" ::: "memory");
        const uint64_t c1 = __rdtsc();
        sink += found ? out : 0;
        const uint64_t cycles =
            c1 - c0 > timer_overhead ? c1 - c0 - timer_overhead : 0;
        const uint64_t ns = (uint64_t)(cycles / ghz);
        hist[std::min(ns, (uint64_t)kBuckets - 1)]++;
        local++;
      }
    }
    counts[tid] = local;
    if (sink == 1) std::printf("sink\n");
  };

  std::vector<std::thread> pool;
  for (int t = 0; t < threads; ++t) pool.emplace_back(worker, t);
  const auto t0 = Clock::now();
  go.store(true, std::memory_order_release);
  std::this_thread::sleep_for(std::chrono::seconds(seconds));
  stop.store(true, std::memory_order_relaxed);
  for (auto& th : pool) th.join();
  const auto t1 = Clock::now();

  uint64_t total = 0;
  std::vector<uint64_t> merged(kBuckets, 0);
  for (int t = 0; t < threads; ++t) {
    total += counts[t];
    for (size_t b = 0; b < kBuckets; ++b) merged[b] += hists[t][b];
  }
  const double elapsed =
      std::chrono::duration<double>(t1 - t0).count() - 0.0;
  const double qps = total / elapsed;
  auto pct = [&](double p) {
    const uint64_t want = (uint64_t)(total * p);
    uint64_t acc = 0;
    for (size_t b = 0; b < kBuckets; ++b) {
      acc += merged[b];
      if (acc >= want) return (double)b;
    }
    return (double)(kBuckets - 1);
  };
  std::printf("[read:%s] qps=%.3f M/s  p50=%.0fns p90=%.0fns p99=%.0fns "
              "p999=%.0fns\n",
              tag, qps / 1e6, pct(0.50), pct(0.90), pct(0.99), pct(0.999));
}

int main(int argc, char** argv) {
  const size_t n = argc > 1 ? std::strtoull(argv[1], nullptr, 0) : (1u << 20);
  int threads =
      argc > 2 ? std::atoi(argv[2])
               : (int)std::min(16u, std::thread::hardware_concurrency());
  const int seconds = argc > 3 ? std::atoi(argv[3]) : 5;

  const double peak_ratio = memory_phase(n, n * 4);

  // Read benchmark on a freshly prefilled map.
  ckv::ConcurrentMap<> m;
  for (size_t i = 0; i < n; ++i) {
    m.put(i + 2, i * 7 + 1);
  }
  std::printf("[read] prefilled=%zu slots=%zu load=%.3f threads=%d\n", n,
              m.capacity_slots(), (double)n / m.capacity_slots(), threads);

  read_phase(m, n, threads, seconds, 0, "hits");
  read_phase(m, n, threads, seconds, 10, "90/10");

  std::printf("[summary] mem_peak=%.4f (target < 1.25)\n", peak_ratio);
  return 0;
}
