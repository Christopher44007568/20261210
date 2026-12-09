// Concurrency stress. All library calls are serialized by the index-wide
// reader/writer lock, so every scan observes one coherent state:
//   * scanner snapshots are strictly ordered, unique and value-consistent;
//   * a delete committed by an owner shard is absent from every later scan
//     and point lookup (the shards are disjoint);
//   * concurrent splits (disjoint high range inserts) and merges (low range
//     deletes) never corrupt the tree.
#include "test_common.hpp"
#include "test_framework.hpp"

#include <atomic>
#include <cstdlib>
#include <chrono>
#include <map>
#include <string>
#include <thread>
#include <vector>

using namespace pi;
using namespace pi_test;

namespace {

bool fast_mode() {
    const char* e = std::getenv("PI_STRESS_FAST");
    return e != nullptr && std::string(e) == "1";
}

struct AtomicChecks {
    std::atomic<long> failures{0};
    std::atomic<unsigned long long> scans{0};
    std::atomic<unsigned long long> ops{0};

    void expect(bool cond, const std::string& msg) {
        if (!cond) {
            failures.fetch_add(1, std::memory_order_relaxed);
            std::printf("    [worker] FAIL: %s\n", msg.c_str());
        }
    }
};

// Validate one scanned snapshot: strictly ascending unique keys and every
// value is the deterministic pure function of its key (no garbage/dangling).
void validate_snapshot(const std::vector<Entry>& v, AtomicChecks& ac,
                       const char* where) {
    for (std::size_t i = 0; i < v.size(); ++i) {
        if (v[i].value != mix(v[i].key)) {
            ac.expect(false, std::string(where) + ": bad value magic at " +
                                  std::to_string(i));
            return;
        }
        if (i > 0 && v[i - 1].key >= v[i].key) {
            ac.expect(false, std::string(where) + ": order/duplicate at " +
                                  std::to_string(i));
            return;
        }
    }
    ac.scans.fetch_add(1, std::memory_order_relaxed);
}

void scanner_loop(const PagedIndex& idx, std::atomic<bool>& stop,
                 AtomicChecks& ac, int id) {
    Rng rng(0x51A7EULL + static_cast<std::uint64_t>(id) * 131U);
    while (!stop.load(std::memory_order_relaxed)) {
        const Key lo = rng.bounded_u64(20000);
        const Key hi = lo + rng.bounded_u64(12000);
        std::vector<Entry> v = rng.bounded(100) < 70 ? idx.scan_all()
                                                      : idx.scan(lo, hi);
        validate_snapshot(v, ac, "scanner");
        if (rng.bounded(4) == 0 && !v.empty()) {
            const Key k = v[rng.bounded(static_cast<std::uint32_t>(v.size()))].key;
            Value out = 0;
            const bool found = idx.get(k, &out);
            // The snapshot was coherent at scan time; a concurrent delete in
            // another shard may remove the key before this lookup, so miss is
            // legal; a hit must still carry the deterministic value.
            if (found) ac.expect(out == mix(k), "point get value mismatch");
        }
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
}

void verifier_loop(const PagedIndex& idx, std::atomic<bool>& stop,
                   AtomicChecks& ac) {
    while (!stop.load(std::memory_order_relaxed)) {
        std::string report;
        if (!idx.verify(&report)) {
            ac.expect(false, std::string("concurrent verify: ") + report);
            return;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
}

}  // namespace

PI_TEST(concurrent_delete_visibility_under_split_merge_churn) {
    const uint32_t cap = fast_mode() ? 2 : 4;
    PagedIndex idx(Config{cap});
    AtomicChecks ac;

    const uint64_t low_n = fast_mode() ? 2000 : 8000;
    const uint64_t high_n = fast_mode() ? 800 : 3000;
    const unsigned n_deleters = fast_mode() ? 3 : 6;
    const unsigned high_writers = fast_mode() ? 2 : 3;
    const unsigned scanners = fast_mode() ? 2 : 3;

    for (uint64_t k = 0; k < low_n; ++k) PI_CHECK(idx.put(k, mix(k)));
    PI_CHECK(idx.verify());

    std::atomic<bool> stop_scan{false};
    std::vector<std::thread> pool;
    for (unsigned s = 0; s < scanners; ++s)
        pool.emplace_back(scanner_loop, std::cref(idx), std::ref(stop_scan),
                          std::ref(ac), static_cast<int>(s));
    pool.emplace_back(verifier_loop, std::cref(idx), std::ref(stop_scan),
                      std::ref(ac));

    // High range is strictly above the preloaded low range and split into
    // disjoint per-writer shards; inserts there force splits while the low
    // shard deletes force merges, all concurrently with scans.
    std::vector<std::thread> writers;
    for (unsigned w = 0; w < high_writers; ++w) {
        writers.emplace_back([&, w] {
            const uint64_t shard = (high_n + high_writers - 1) / high_writers;
            const uint64_t begin = low_n + static_cast<uint64_t>(w) * shard;
            const uint64_t end = std::min(low_n + high_n, begin + shard);
            for (uint64_t k = begin; k < end; ++k) {
                idx.put(k, mix(k));
                ac.ops.fetch_add(1);
            }
        });
    }

    // Each deleter owns a disjoint low-key shard; after every commit it must
    // observe the deletion through point get and a fresh page scan.
    std::vector<std::thread> deleters;
    for (unsigned d = 0; d < n_deleters; ++d) {
        deleters.emplace_back([&, d] {
            const uint64_t shard = (low_n + n_deleters - 1) / n_deleters;
            const uint64_t begin = static_cast<uint64_t>(d) * shard;
            const uint64_t end = std::min(low_n, begin + shard);
            for (uint64_t k = begin; k < end; ++k) {
                const bool removed = idx.erase(k);
                ac.expect(removed, "erase of preloaded key returned false");
                Value v = 1;
                const bool visible_get = idx.get(k, &v);
                ac.expect(!visible_get, "deleted key still visible via get");
                const auto again = idx.scan(k, k);
                ac.expect(again.empty(),
                          "deleted key present in subsequent page scan");
                ac.ops.fetch_add(1);
            }
        });
    }

    for (auto& t : deleters) t.join();
    for (auto& t : writers) t.join();
    stop_scan.store(true);
    for (auto& t : pool) t.join();

    PI_CHECK_EQ(ac.failures.load(), 0L);
    PI_CHECK_EQ(idx.size(), static_cast<std::size_t>(high_n));
    PI_CHECK(idx.scan(0, low_n - 1).empty());
    const auto high = idx.scan(low_n, low_n + high_n - 1);
    PI_CHECK_EQ(high.size(), static_cast<std::size_t>(high_n));
    for (std::size_t i = 0; i < high.size(); ++i) {
        PI_CHECK_EQ(high[i].key, low_n + i);
        PI_CHECK_EQ(high[i].value, mix(low_n + i));
    }
    PI_CHECK(verify_or_print(idx, "concurrent-visibility-final"));
    std::printf("    scans=%llu worker_ops=%llu\n",
                (unsigned long long)ac.scans.load(),
                (unsigned long long)ac.ops.load());
}

PI_TEST(concurrent_disjoint_owners_final_oracle) {
    const uint32_t cap = fast_mode() ? 2 : 3;
    PagedIndex idx(Config{cap});
    AtomicChecks ac;

    const unsigned owners = fast_mode() ? 3 : 6;
    const uint64_t domain_per_owner = fast_mode() ? 800 : 3000;
    const uint32_t ops_per_owner = fast_mode() ? 800 : 4000;
    const unsigned scanners = fast_mode() ? 2 : 4;

    std::atomic<bool> stop{false};
    std::vector<std::thread> readers;
    for (unsigned s = 0; s < scanners; ++s)
        readers.emplace_back(scanner_loop, std::cref(idx), std::ref(stop),
                             std::ref(ac), static_cast<int>(100 + s));
    readers.emplace_back(verifier_loop, std::cref(idx), std::ref(stop),
                         std::ref(ac));

    std::vector<std::map<Key, Value>> expected(owners);
    std::vector<std::thread> workers;
    for (unsigned w = 0; w < owners; ++w) {
        workers.emplace_back([&, w] {
            Rng rng(0xC0FFEEULL + w * 9973);
            const Key base = static_cast<Key>(w) * domain_per_owner;
            auto& ref = expected[w];
            for (uint32_t op = 0; op < ops_per_owner; ++op) {
                const Key k = base + rng.bounded_u64(domain_per_owner);
                const uint32_t act = rng.bounded(100);
                if (act < 55) {
                    idx.put(k, mix(k));
                    ref[k] = mix(k);
                } else if (act < 80) {
                    idx.erase(k);
                    ref.erase(k);
                } else {
                    Value out = 0;
                    const bool found = idx.get(k, &out);
                    ac.expect(found == (ref.count(k) != 0),
                              "owner get disagrees with local oracle");
                    if (found) ac.expect(out == mix(k), "owner get bad value");
                }
                ac.ops.fetch_add(1);
            }
        });
    }
    for (auto& t : workers) t.join();
    stop.store(true);
    for (auto& t : readers) t.join();

    std::map<Key, Value> oracle;
    for (auto& m : expected) oracle.insert(m.begin(), m.end());
    PI_CHECK_EQ(ac.failures.load(), 0L);
    PI_CHECK_EQ(idx.size(), oracle.size());
    PI_CHECK(same_entries(idx.scan_all(), oracle, "chaos-oracle"));
    PI_CHECK(verify_or_print(idx, "chaos-final"));
    std::printf("    owner_ops=%llu scans=%llu final=%zu\n",
                (unsigned long long)ac.ops.load(),
                (unsigned long long)ac.scans.load(), oracle.size());
}

PI_TEST(concurrent_shared_hot_key_contention) {
    PagedIndex idx(Config{2});
    AtomicChecks ac;
    const unsigned threads = fast_mode() ? 4 : 8;
    const uint32_t ops = fast_mode() ? 2000 : 20000;

    std::atomic<bool> stop{false};
    std::vector<std::thread> readers;
    for (unsigned s = 0; s < 2; ++s)
        readers.emplace_back(scanner_loop, std::cref(idx), std::ref(stop),
                             std::ref(ac), static_cast<int>(200 + s));

    std::vector<std::thread> workers;
    for (unsigned t = 0; t < threads; ++t) {
        workers.emplace_back([&, t] {
            Rng rng(0xBEEF + t * 131);
            for (uint32_t i = 0; i < ops; ++i) {
                const Key k = rng.bounded_u64(16);  // tiny hot domain
                const uint32_t act = rng.bounded(3);
                if (act == 0) idx.put(k, mix(k));
                else if (act == 1) idx.erase(k);
                else {
                    Value v = 0;
                    idx.get(k, &v);
                }
                ac.ops.fetch_add(1);
            }
        });
    }
    for (auto& t : workers) t.join();
    stop.store(true);
    for (auto& t : readers) t.join();

    PI_CHECK_EQ(ac.failures.load(), 0L);
    PI_CHECK(verify_or_print(idx, "hot-final"));
    // A final scan must itself be ordered and value-consistent.
    validate_snapshot(idx.scan_all(), ac, "hot-final-scan");
    PI_CHECK_EQ(ac.failures.load(), 0L);
}

int main() { return pi_test::run_all("test_concurrency"); }
