// Correctness / structure / differential tests for the paged index.
#include "test_common.hpp"
#include "test_framework.hpp"

#include <algorithm>
#include <cstdint>
#include <map>
#include <set>
#include <stdexcept>
#include <vector>

using namespace pi;
using namespace pi_test;

PI_TEST(empty_tree_contract) {
    Config cfg;
    cfg.page_capacity = 4;
    PagedIndex idx(cfg);
    PI_CHECK_EQ(idx.size(), 0u);
    PI_CHECK(idx.empty());
    Value v = 12345;
    PI_CHECK(!idx.get(0, &v));
    PI_CHECK_EQ(v, 12345u);  // out untouched on miss
    PI_CHECK(!idx.erase(0));
    PI_CHECK(idx.scan_all().empty());
    PI_CHECK(idx.scan(10, 20).empty());
    PI_CHECK(idx.scan(0, UINT64_MAX).empty());
    PI_CHECK(verify_or_print(idx, "empty"));
    const Stats s = idx.stats();
    PI_CHECK_EQ(s.live_entries, 0u);
    PI_CHECK_EQ(s.live_pages, 1u);
    PI_CHECK_EQ(s.height, 1u);
}

PI_TEST(single_key_lifecycle) {
    PagedIndex idx(Config{2});
    PI_CHECK(idx.put(42, mix(42)));
    PI_CHECK(!idx.put(42, 999));  // update returns false
    Value v = 0;
    PI_CHECK(idx.get(42, &v));
    PI_CHECK_EQ(v, 999u);
    PI_CHECK(idx.size() == 1u);
    auto all = idx.scan_all();
    PI_CHECK_EQ(all.size(), 1u);
    PI_CHECK_EQ(all[0].key, 42u);
    PI_CHECK_EQ(all[0].value, 999u);
    PI_CHECK(idx.erase(42));
    PI_CHECK(!idx.erase(42));
    PI_CHECK_EQ(idx.size(), 0u);
    PI_CHECK(!idx.get(42, &v));
    PI_CHECK(idx.scan_all().empty());
    PI_CHECK(verify_or_print(idx, "after-delete"));
    // Re-insert after reaching empty works and reuses the canonical root.
    PI_CHECK(idx.put(7, mix(7)));
    PI_CHECK(idx.get(7, &v));
    PI_CHECK_EQ(v, mix(7));
    PI_CHECK(verify_or_print(idx, "reinsert"));
}

PI_TEST(delete_all_returns_to_empty_and_rebuilds) {
    for (uint32_t cap : {2u, 3u, 4u, 8u}) {
        PagedIndex idx(Config{cap});
        const uint64_t n = 4000;
        std::vector<uint64_t> keys(n);
        for (uint64_t i = 0; i < n; ++i) keys[i] = i * 7 + 1;
        Rng rng(1000 + cap);
        for (uint64_t i = n - 1; i > 0; --i) {
            uint64_t j = rng.bounded_u64(i + 1);
            std::swap(keys[i], keys[j]);
        }
        for (auto k : keys) PI_CHECK(idx.put(k, mix(k)));
        PI_CHECK_EQ(idx.size(), n);
        PI_CHECK(verify_or_print(idx, "loaded"));

        // Delete in a second random order.
        for (uint64_t i = n - 1; i > 0; --i) {
            uint64_t j = rng.bounded_u64(i + 1);
            std::swap(keys[i], keys[j]);
        }
        for (auto k : keys) {
            PI_CHECK(idx.erase(k));
            Value v;
            PI_CHECK(!idx.get(k, &v));
        }
        PI_CHECK_EQ(idx.size(), 0u);
        PI_CHECK(idx.scan_all().empty());
        PI_CHECK(verify_or_print(idx, "delete-all"));
        const Stats s = idx.stats();
        PI_CHECK_EQ(s.live_pages, 1u);
        PI_CHECK_EQ(s.height, 1u);

        // Rebuild with a different key pattern; must match a fresh reference.
        std::map<Key, Value> ref;
        for (uint64_t i = 0; i < 2000; ++i) {
            Key k = 100000 + (i * 13) % 5000;
            if (ref.emplace(k, mix(k)).second) PI_CHECK(idx.put(k, mix(k)));
        }
        PI_CHECK(same_entries(idx.scan_all(), ref, "rebuild"));
        PI_CHECK(verify_or_print(idx, "rebuild-verify"));
    }
}

PI_TEST(sequential_insert_long_scan_and_ranges) {
    const uint32_t cap = 4;
    PagedIndex idx(Config{cap});
    const uint64_t n = 100000;
    for (uint64_t i = 0; i < n; ++i) PI_CHECK(idx.put(i, mix(i)));
    PI_CHECK_EQ(idx.size(), n);
    PI_CHECK(verify_or_print(idx, "sequential-100k"));

    auto all = idx.scan_all();
    PI_CHECK_EQ(all.size(), static_cast<size_t>(n));
    for (uint64_t i = 0; i < n; ++i) {
        PI_CHECK(all[i].key == i);
        PI_CHECK(all[i].value == mix(i));
    }

    // Boundary-heavy range scans.
    struct Range {
        Key lo, hi;
    };
    const Range ranges[] = {
        {0, 0},         {1, 1},           {n - 1, n - 1},
        {n, n},         {0, n - 1},       {0, 10},
        {10, 20},       {n - 100, n - 1}, {n - 50, n + 50},
        {12345, 12399}, {0, UINT64_MAX},  {UINT64_MAX, UINT64_MAX},
    };
    for (const auto& r : ranges) {
        std::map<Key, Value> ref;
        for (uint64_t k = r.lo; k <= r.hi && k < n; ++k) ref[k] = mix(k);
        // Avoid overflow loop when hi == UINT64_MAX: the k < n guard stops it.
        PI_CHECK(check_scan_range(idx, ref, r.lo, r.hi, "boundary"));
    }

    // Streaming callback must see the same ordered sequence and stop early.
    std::size_t seen = 0;
    Key last = 0;
    bool order_ok = true;
    std::size_t visited = idx.scan_range(1000, 5000, [&](const Entry& e) {
        if (seen > 0 && e.key <= last) order_ok = false;
        last = e.key;
        ++seen;
        return true;
    });
    PI_CHECK_EQ(visited, 4001u);
    PI_CHECK_EQ(seen, 4001u);
    PI_CHECK(order_ok);

    std::size_t stopped = 0;
    idx.scan_range(0, n - 1, [&](const Entry&) {
        ++stopped;
        return stopped < 10;
    });
    PI_CHECK_EQ(stopped, 10u);
}

PI_TEST(randomized_differential_matrix) {
    const uint32_t caps[] = {2, 3, 4, 5, 8, 16};
    for (uint32_t cap : caps) {
        for (uint32_t seed = 1; seed <= 6; ++seed) {
            PagedIndex idx(Config{cap});
            std::map<Key, Value> ref;
            Rng rng(seed * 7919u + cap * 104729u);
            const uint32_t ops = 12000;
            const uint64_t domain = 4000 + cap * 64;

            for (uint32_t op = 0; op < ops; ++op) {
                const uint32_t kind = rng.bounded(100);
                const Key k = rng.bounded_u64(domain);
                if (kind < 45) {
                    const Value v = mix(k + op);
                    const bool inserted = idx.put(k, v);
                    auto it = ref.find(k);
                    if (it == ref.end()) {
                        ref.emplace(k, v);
                        PI_CHECK(inserted);
                    } else {
                        it->second = v;
                        PI_CHECK(!inserted);
                    }
                } else if (kind < 65) {
                    Value got = 0;
                    const bool found = idx.get(k, &got);
                    auto it = ref.find(k);
                    PI_CHECK(found == (it != ref.end()));
                    if (it != ref.end()) PI_CHECK_EQ(got, it->second);
                } else if (kind < 85) {
                    const bool removed = idx.erase(k);
                    const bool existed = ref.erase(k) > 0;
                    PI_CHECK(removed == existed);
                } else {
                    // Range scan vs oracle at random bounds.
                    Key lo = rng.bounded_u64(domain + 200);
                    Key hi = lo + rng.bounded_u64(domain);
                    PI_CHECK(check_scan_range(idx, ref, lo, hi, "rand-range"));
                }

                if (op % 1000 == 999) {
                    PI_CHECK_EQ(idx.size(), ref.size());
                    PI_CHECK(same_entries(idx.scan_all(), ref, "phase"));
                    PI_CHECK(verify_or_print(idx, "phase-verify"));
                }
            }
            PI_CHECK_EQ(idx.size(), ref.size());
            PI_CHECK(same_entries(idx.scan_all(), ref, "final"));
            PI_CHECK(verify_or_print(idx, "final-verify"));

            const Stats s = idx.stats();
            std::printf("    cap=%u seed=%u final_entries=%zu height=%u "
                        "peak_ratio=%.3f live_ratio=%.3f peak_idx=%llu "
                        "net=%llu\n",
                        cap, seed, ref.size(), s.height, s.peak_resource_ratio,
                        s.max_live_ratio,
                        (unsigned long long)s.peak_index_bytes,
                        (unsigned long long)s.peak_net_data_bytes);
        }
    }
}

PI_TEST(tiny_domain_heavy_churn_forces_merge_paths) {
    // Domain smaller than a handful of pages: repeated splits and merges with
    // capacity 2, exercising borrow/merge/root-collapse aggressively.
    for (uint32_t cap : {2u, 3u, 4u}) {
        PagedIndex idx(Config{cap});
        std::map<Key, Value> ref;
        Rng rng(987654 + cap);
        const Key domain = 12;
        for (uint32_t op = 0; op < 60000; ++op) {
            const Key k = rng.bounded_u64(domain);
            const uint32_t act = rng.bounded(3);
            if (act == 0) {
                idx.put(k, mix(k + op));
                ref[k] = mix(k + op);
            } else if (act == 1) {
                idx.erase(k);
                ref.erase(k);
            } else {
                Value v = 0xDEAD;
                const bool found = idx.get(k, &v);
                PI_CHECK(found == (ref.count(k) != 0));
                if (found) PI_CHECK_EQ(v, ref.at(k));
            }
            if (op % 2000 == 1999) {
                PI_CHECK(same_entries(idx.scan_all(), ref, "tiny-phase"));
                PI_CHECK(verify_or_print(idx, "tiny-verify"));
            }
        }
        PI_CHECK(same_entries(idx.scan_all(), ref, "tiny-final"));
        PI_CHECK(verify_or_print(idx, "tiny-final-verify"));
    }
}

PI_TEST(range_scan_does_not_mutate_and_returns_copies) {
    PagedIndex idx(Config{3});
    for (uint64_t i = 0; i < 500; ++i) idx.put(i * 2, mix(i));
    const auto a = idx.scan(10, 900);
    const auto b = idx.scan(10, 900);
    PI_CHECK_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
        PI_CHECK(a[i].key == b[i].key);
        PI_CHECK(a[i].value == b[i].value);
    }
    // Mutate after the copy is taken; the returned vector stays owned.
    idx.put(1000000, 1);
    idx.erase(10);
    PI_CHECK(a.size() == b.size());
    PI_CHECK(a.front().key <= 900);
}

PI_TEST(invalid_capacity_rejected) {
    bool threw = false;
    try {
        PagedIndex idx(Config{1});
    } catch (const std::invalid_argument&) {
        threw = true;
    }
    PI_CHECK(threw);
}

int main() { return pi_test::run_all("test_core"); }
