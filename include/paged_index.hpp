// paged_index.hpp — ordered key-value page index (in-memory paged B+tree).
//
// Contract summary:
//   * Keys and values are fixed-width uint64_t (net payload = 16 bytes/entry).
//   * Every page has a fixed capacity given by Config::page_capacity (>= 2).
//     Leaf pages store sorted KV entries and are linked in key order; internal
//     pages store separator keys (page summaries) plus child references.
//   * All public calls are thread-safe. A range scan holds a shared lock for its
//     whole duration, so it observes one coherent tree state: results are
//     strictly ordered, complete for that state, and own their copied values
//     (no dangling references). Mutations take the exclusive lock.
//   * Deleted keys are physically removed (no tombstones / version retention).
//
// The library has zero third-party dependencies and builds with C++17.

#pragma once

#include <cstdint>
#include <cstddef>
#include <functional>
#include <string>
#include <vector>

namespace pi {

using Key = std::uint64_t;
using Value = std::uint64_t;

struct Entry {
    Key key;
    Value value;
};

struct Config {
    // Maximum number of KV entries in a leaf page and maximum number of
    // separator keys in an internal page. Very small values (2..8) are fully
    // supported and exercised by the test matrix.
    std::uint32_t page_capacity = 8;

    // Number of fixed-size page frames per slab in the page pool.
    std::uint32_t frames_per_slab = 128;
};

struct Stats {
    std::uint32_t capacity = 0;
    std::uint32_t height = 1;
    std::uint64_t live_entries = 0;
    std::uint64_t live_leaf_pages = 0;
    std::uint64_t live_internal_pages = 0;
    std::uint64_t live_pages = 0;

    // Bytes actually reserved by the page-frame slab pools (the index's page
    // storage), including retained free frames reused by later splits.
    std::uint64_t page_pool_bytes = 0;
    // Small metadata vectors (free-id lists) capacity.
    std::uint64_t metadata_bytes = 0;
    // Total accounted index resource at the latest sample.
    std::uint64_t index_bytes = 0;

    // High-water marks across the whole lifetime of the index.
    std::uint64_t peak_index_bytes = 0;
    std::uint64_t peak_net_data_bytes = 0;
    // peak_index_bytes / peak_net_data_bytes (0 when no data yet).
    double peak_resource_ratio = 0.0;
    // Largest instantaneous index_bytes / (live_entries * 16), sampled once the
    // tree holds at least 1024 entries.
    double max_live_ratio = 0.0;
};

class PagedIndex {
public:
    explicit PagedIndex(Config config = {});
    ~PagedIndex();

    PagedIndex(const PagedIndex&) = delete;
    PagedIndex& operator=(const PagedIndex&) = delete;
    PagedIndex(PagedIndex&&) = delete;
    PagedIndex& operator=(PagedIndex&&) = delete;

    // Insert or update. Returns true when a new key was inserted, false when an
    // existing key's value was overwritten.
    bool put(Key key, Value value);

    // Point lookup. Returns true and sets *out when the key exists.
    bool get(Key key, Value* out) const;

    // Remove a key. Returns true when an entry was removed.
    bool erase(Key key);

    // Number of live entries.
    std::size_t size() const;
    bool empty() const;

    // Inclusive ordered range [lo, hi]. Returns copied entries in ascending
    // key order. A scan is atomic with respect to concurrent mutations.
    std::vector<Entry> scan(Key lo, Key hi) const;
    std::vector<Entry> scan_all() const;

    // Streaming ordered range scan. The callback runs while the scan's shared
    // lock is held; the Entry reference is valid only during the callback.
    // Return false from the callback to stop early. Returns entries visited.
    std::size_t scan_range(Key lo, Key hi,
                           const std::function<bool(const Entry&)>& callback) const;

    // Resource / structure statistics and high-water accounting.
    Stats stats() const;

    // Validate all B+tree invariants (ordering, separators, leaf chain,
    // uniform height, page reachability). Returns true on success; on failure
    // *report (when non-null) receives a human-readable diagnosis.
    bool verify(std::string* report = nullptr) const;

    // Human-readable tree dump for debugging / examples.
    std::string dump() const;

private:
    struct Impl;
    Impl* impl_;
};

// Deterministic mixing used by tests/benchmarks to derive a checkable value
// from a key (pure function, no state).
Value test_value(Key key);

}  // namespace pi
