// Deterministic correctness suite for ckv::ConcurrentMap.
//
// 1. Model test: random put/overwrite/erase against std::unordered_map;
//    after EVERY operation the full contents are compared with the
//    reference, recently erased keys are checked for non-resurrection,
//    and absent keys are sampled. Run under the default hash and under
//    adversarial collision-forcing hashes.
// 2. Concurrent test: readers hammer the map while the writer churns
//    inserts/erases/overwrites and repeatedly forces segment grow/shrink
//    cycles. Readers must never observe a lost item, a stale value, or a
//    resurrected key (validated through per-key seqlocks).

#include "concurrent_map.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <thread>
#include <unordered_map>
#include <vector>

static int g_failures = 0;

#define CHECK(cond, ...)                                       \
  do {                                                         \
    if (!(cond)) {                                             \
      std::printf("FAIL %s:%d: ", __FILE__, __LINE__);         \
      std::printf(__VA_ARGS__);                                \
      std::printf("\n");                                       \
      if (++g_failures > 20) std::exit(1);                     \
    }                                                          \
  } while (0)

template <uint64_t M>
struct ModHash {
  uint64_t operator()(uint64_t k) const noexcept { return k % M; }
};

template <typename MapT>
static void verify_full(const MapT& m,
                        const std::unordered_map<uint64_t, uint64_t>& ref,
                        const std::vector<uint64_t>& erased_hist,
                        std::mt19937_64& rng) {
  CHECK(m.size() == ref.size(), "size mismatch: map=%zu ref=%zu", m.size(),
        ref.size());
  uint64_t out = 0;
  for (const auto& kv : ref) {
    const bool ok = m.get(kv.first, out);
    CHECK(ok, "lost key %llu", (unsigned long long)kv.first);
    if (ok)
      CHECK(out == kv.second, "wrong value for key %llu: got %llu want %llu",
            (unsigned long long)kv.first, (unsigned long long)out,
            (unsigned long long)kv.second);
  }
  // Recently erased keys must never come back.
  for (uint64_t k : erased_hist) {
    if (ref.count(k)) continue;
    CHECK(!m.get(k, out), "resurrected key %llu", (unsigned long long)k);
  }
  // Random domain sampling for phantom entries.
  for (int i = 0; i < 64; ++i) {
    const uint64_t k = rng();
    if (ref.count(k)) continue;
    CHECK(!m.get(k, out), "phantom key %llu", (unsigned long long)k);
  }
}

template <typename MapT>
static void model_test(const char* name, uint64_t seed, size_t ops,
                       uint64_t key_space) {
  MapT m;
  std::unordered_map<uint64_t, uint64_t> ref;
  std::vector<uint64_t> erased_hist;
  size_t erased_pos = 0;
  erased_hist.resize(256, ~0ull);
  std::mt19937_64 rng(seed);

  auto note_erased = [&](uint64_t k) {
    erased_hist[erased_pos++ % erased_hist.size()] = k;
  };
  auto pick_key = [&]() -> uint64_t {
    const uint64_t r = rng() % (key_space + 8);
    if (r == key_space) return 0;       // exercises the EMPTY sentinel side slot
    if (r == key_space + 1) return ~0ull;  // exercises the TOMB sentinel side slot
    return r + 2;
  };

  for (size_t op = 0; op < ops; ++op) {
    const uint64_t roll = rng() % 100;
    if (roll < 40 || ref.empty()) {
      const uint64_t k = pick_key();
      const uint64_t v = rng();
      m.put(k, v);
      ref[k] = v;
    } else if (roll < 65) {  // overwrite an existing key
      auto it = ref.begin();
      std::advance(it, rng() % ref.size());
      const uint64_t v = rng();
      m.put(it->first, v);
      ref[it->first] = v;
    } else if (roll < 90) {  // erase an existing key
      auto it = ref.begin();
      std::advance(it, rng() % ref.size());
      const uint64_t k = it->first;
      ref.erase(it);
      CHECK(m.erase(k), "erase of existing key %llu failed",
            (unsigned long long)k);
      note_erased(k);
    } else {  // erase a (usually absent) random key
      const uint64_t k = pick_key();
      const bool was = ref.erase(k) > 0;
      CHECK(m.erase(k) == was, "erase result mismatch for key %llu",
            (unsigned long long)k);
      if (was) note_erased(k);
    }
    verify_full(m, ref, erased_hist, rng);  // after EVERY operation
  }
  std::printf("ok: %-28s ops=%zu final_size=%zu slots=%zu\n", name, ops,
              ref.size(), m.capacity_slots());
}

static void special_keys_test() {
  ckv::ConcurrentMap<> m;
  uint64_t out = 0;
  CHECK(!m.get(0, out) && !m.get(~0ull, out), "sentinels must start absent");
  m.put(0, 111);
  m.put(~0ull, 222);
  CHECK(m.get(0, out) && out == 111, "key 0 lost");
  CHECK(m.get(~0ull, out) && out == 222, "key ~0 lost");
  CHECK(m.size() == 2, "side slot size accounting");
  m.put(0, 333);
  CHECK(m.get(0, out) && out == 333, "key 0 overwrite lost");
  CHECK(m.erase(0) && !m.erase(0), "key 0 erase");
  CHECK(!m.get(0, out), "key 0 resurrected");
  CHECK(m.erase(~0ull) && !m.get(~0ull, out), "key ~0 erase");
  CHECK(m.size() == 0, "side slot size accounting after erase");
  std::printf("ok: %-28s\n", "special sentinel keys");
}

// ---------------------------------------------------------------------------
// Concurrent read-during-resize validation.
// ---------------------------------------------------------------------------

struct ChurnSlot {
  std::atomic<uint64_t> seq{0};      // odd = writer mid-update
  std::atomic<uint64_t> value{0};
  std::atomic<int> present{0};
};

static uint64_t stable_key(size_t i) { return 2'000'000'000ull + 2 * i; }
static uint64_t stable_val(size_t i) { return i * 0x9e3779b97f4a7c15ull + 7; }
static uint64_t churn_key(size_t j) { return 4'000'000'000ull + 2 * j; }
static uint64_t burst_key(size_t j) { return 6'000'000'000ull + 2 * j; }

template <int SegBits>
static void concurrent_test(const char* name, size_t stable_n, size_t churn_n,
                            size_t burst_n, int cycles, int n_readers) {
  ckv::ConcurrentMap<ckv::DefaultHash, SegBits> m;
  for (size_t i = 0; i < stable_n; ++i) m.put(stable_key(i), stable_val(i));

  std::vector<ChurnSlot> expected(churn_n);
  std::atomic<bool> stop{false};
  std::atomic<uint64_t> violations{0};
  std::atomic<uint64_t> reads{0};

  auto reader = [&](int id) {
    std::mt19937_64 rng(0xC0FFEE + id);
    uint64_t out = 0;
    while (!stop.load(std::memory_order_relaxed)) {
      for (int b = 0; b < 256; ++b) {
        if (rng() & 1) {
          // Stable keys: present for the whole test, must never be lost,
          // including while their segment is being resized.
          const size_t i = rng() % stable_n;
          if (!m.get(stable_key(i), out) || out != stable_val(i))
            violations.fetch_add(1, std::memory_order_relaxed);
        } else {
          // Churn keys: compare against the seqlock-protected reference.
          const size_t j = rng() % churn_n;
          ChurnSlot& e = expected[j];
          const uint64_t s1 = e.seq.load(std::memory_order_acquire);
          const int p = e.present.load(std::memory_order_relaxed);
          const uint64_t v = e.value.load(std::memory_order_relaxed);
          const bool got = m.get(churn_key(j), out);
          const uint64_t s2 = e.seq.load(std::memory_order_acquire);
          if (s1 == s2 && !(s1 & 1)) {
            if (p && (!got || out != v))
              violations.fetch_add(1, std::memory_order_relaxed);  // lost/stale
            if (!p && got)
              violations.fetch_add(1, std::memory_order_relaxed);  // resurrected
          }
        }
      }
      reads.fetch_add(256, std::memory_order_relaxed);
    }
  };

  std::vector<std::thread> threads;
  for (int t = 0; t < n_readers; ++t) threads.emplace_back(reader, t);

  std::mt19937_64 rng(12345);
  for (int c = 0; c < cycles; ++c) {
    // Burst-insert: forces every segment to grow while readers are probing.
    for (size_t j = 0; j < burst_n; ++j) m.put(burst_key(j), j + 1);
    // Churn: mixed put/overwrite/erase on the churn key range.
    for (size_t op = 0; op < churn_n * 4; ++op) {
      const size_t j = rng() % churn_n;
      ChurnSlot& e = expected[j];
      e.seq.fetch_add(1, std::memory_order_release);  // odd: update in flight
      if (e.present.load(std::memory_order_relaxed) && (rng() % 3 == 0)) {
        m.erase(churn_key(j));
        e.present.store(0, std::memory_order_relaxed);
      } else {
        const uint64_t v = rng();
        m.put(churn_key(j), v);
        e.value.store(v, std::memory_order_relaxed);
        e.present.store(1, std::memory_order_relaxed);
      }
      e.seq.fetch_add(1, std::memory_order_release);  // even: consistent
    }
    // Burst-erase: forces shrink + tombstone-rebuild resizes.
    for (size_t j = 0; j < burst_n; ++j) m.erase(burst_key(j));
  }

  stop.store(true, std::memory_order_relaxed);
  for (auto& t : threads) t.join();

  // Final single-threaded reconciliation against the reference state.
  uint64_t out = 0;
  for (size_t i = 0; i < stable_n; ++i) {
    CHECK(m.get(stable_key(i), out) && out == stable_val(i),
          "final: stable key %zu lost", i);
  }
  for (size_t j = 0; j < churn_n; ++j) {
    const bool got = m.get(churn_key(j), out);
    if (expected[j].present.load()) {
      CHECK(got && out == expected[j].value.load(),
            "final: churn key %zu lost/stale", j);
    } else {
      CHECK(!got, "final: churn key %zu resurrected", j);
    }
  }
  for (size_t j = 0; j < burst_n; ++j)
    CHECK(!m.get(burst_key(j), out), "final: burst key %zu resurrected", j);

  CHECK(violations.load() == 0, "concurrent violations: %llu",
        (unsigned long long)violations.load());
  std::printf("ok: %-28s readers=%d reads=%llu violations=%llu size=%zu\n",
              name, n_readers, (unsigned long long)reads.load(),
              (unsigned long long)violations.load(), m.size());
}

int main() {
  // Model tests: full reference comparison after every single operation.
  model_test<ckv::ConcurrentMap<ckv::DefaultHash, 3>>("model default/8seg", 1,
                                                      30000, 6000);
  model_test<ckv::ConcurrentMap<ckv::DefaultHash, 8>>("model default/256seg",
                                                      2, 30000, 6000);
  model_test<ckv::ConcurrentMap<ModHash<1>, 4>>("model all-collide", 3, 3000,
                                                400);
  model_test<ckv::ConcurrentMap<ModHash<5>, 4>>("model 5-way-collide", 4,
                                                6000, 1200);
  special_keys_test();

  // Concurrency: no lost items during resize, no resurrection, no staleness.
  concurrent_test<4>("concurrent grow/shrink", 100000, 4096, 20000, 12, 8);

  if (g_failures) {
    std::printf("FAILED: %d failures\n", g_failures);
    return 1;
  }
  std::printf("ALL CORRECTNESS TESTS PASSED\n");
  return 0;
}
