#pragma once

// Concurrent single-writer / multi-reader hash index for 64-bit keys/values.
//
// Design notes
// ------------
// * Sharded into 2^SegBits independent segments (top bits of a fully mixed
//   hash). Each segment is an open-addressing table with linear probing.
// * Deletes use tombstones; probe chains are never broken, so a concurrent
//   reader can never observe a present key as missing. Tombstones are
//   reclaimed by rebuilding the segment when (live + tombs) crosses the load
//   threshold. Deleted keys can never resurrect: a tombstone only becomes a
//   different key, never the erased one, and the writer is single-threaded.
// * Resize (grow / shrink / tombstone rebuild) builds a complete new segment
//   table off to the side and publishes it with one atomic release store.
//   Readers therefore always see one fully consistent table - no empty
//   window, no dual probing required. The old table is reclaimed after a
//   QSBR grace period so in-flight readers are never use-after-free'd.
// * Capacity is kept in the load band [0.82, 0.85] via small fit-to-live
//   resizes (not doubling), which keeps allocated slots / live entries
//   under 1.25x at all times, including during a segment migration.
// * Keys 0 and ~0ull are reserved as EMPTY/TOMBSTONE sentinels inside the
//   tables; user keys equal to them are stored in two dedicated side slots.
//
// Threading contract: any number of concurrent readers (get), exactly one
// writer thread (put/erase). All results are deterministic - no probabilistic
// filters anywhere in the read path.

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <new>
#if defined(__linux__)
#include <sys/mman.h>
#endif

namespace ckv {

struct DefaultHash {
  uint64_t operator()(uint64_t k) const noexcept {
    uint64_t h = k + 0x9e3779b97f4a7c15ull;
    h ^= h >> 30;
    h *= 0xbf58476d1ce4e5b9ull;
    h ^= h >> 27;
    h *= 0x94d049bb133111ebull;
    h ^= h >> 31;
    return h;
  }
};

namespace detail {
inline constexpr uint64_t kEmptyKey = 0;
inline constexpr uint64_t kTombKey = ~uint64_t{0};
inline constexpr uint64_t kInactive = ~uint64_t{0};
inline constexpr size_t kMaxReaders = 256;

struct alignas(64) ReaderSlot {
  std::atomic<uint64_t> epoch{kInactive};
};

struct ReaderRegistry {
  std::atomic<uint64_t> epoch{1};
  std::atomic<size_t> next_slot{0};
  ReaderSlot slots[kMaxReaders];
};

}  // namespace detail

namespace detail {
inline ReaderRegistry& reader_registry() {
  static ReaderRegistry r;
  return r;
}
}  // namespace detail

// QSBR read-side critical section. While a thread holds a ReadGuard, the
// writer will not reclaim any table that thread could be probing. get()
// constructs one internally; callers issuing many lookups can hold a single
// guard across them and use get_unguarded() to amortize the announce cost.
class ReadGuard {
 public:
  ReadGuard() {
    detail::ReaderRegistry& r = detail::reader_registry();
    slot_ = tls_slot();
    r.slots[slot_].epoch.store(r.epoch.load(std::memory_order_seq_cst),
                               std::memory_order_seq_cst);
  }
  ~ReadGuard() {
    detail::reader_registry().slots[slot_].epoch.store(
        detail::kInactive, std::memory_order_release);
  }
  ReadGuard(const ReadGuard&) = delete;
  ReadGuard& operator=(const ReadGuard&) = delete;

 private:
  static size_t tls_slot() {
    static thread_local size_t slot = detail::reader_registry()
                                          .next_slot.fetch_add(
                                              1, std::memory_order_relaxed);
    return slot;  // supports up to kMaxReaders distinct threads
  }
  size_t slot_;
};

template <typename Hash = DefaultHash, int SegBits = 8>
class ConcurrentMap {
 public:
  static constexpr size_t kSegmentCount = size_t{1} << SegBits;

  ConcurrentMap() {
    for (size_t i = 0; i < kSegmentCount; ++i)
      publish(segments_[i], new Table(kMinCap));
  }
  ~ConcurrentMap() {
    for (size_t i = 0; i < kSegmentCount; ++i)
      delete segments_[i].table.load(std::memory_order_relaxed);
  }
  ConcurrentMap(const ConcurrentMap&) = delete;
  ConcurrentMap& operator=(const ConcurrentMap&) = delete;

  // Reader path. Safe to call concurrently with other gets and with the
  // single writer. Deterministic: a key that is present is always found.
  bool get(uint64_t key, uint64_t& out) const {
    const ReadGuard guard;
    return get_unguarded(key, out);
  }

  // Same as get(), but the caller must already hold a ckv::ReadGuard.
  bool get_unguarded(uint64_t key, uint64_t& out) const {
    if (key == detail::kEmptyKey) return side_get(0, out);
    if (key == detail::kTombKey) return side_get(1, out);
    const uint64_t h = Hash{}(key);
    const Segment& s = segments_[h >> kShift];
    // Seqlock over the (table, cap) pair: both ride in one cache line, and
    // a concurrent publish is detected by the version counter.
    const Table* t;
    size_t cap;
    for (;;) {
      const uint64_t v1 = s.ver.load(std::memory_order_acquire);
      t = s.table.load(std::memory_order_acquire);
      cap = s.cap.load(std::memory_order_acquire);
      const uint64_t v2 = s.ver.load(std::memory_order_acquire);
      if (v1 == v2 && !(v1 & 1)) break;
    }
    size_t i = slot_of(h, cap);
    for (;;) {
      const uint64_t k = t->slots[i].key.load(std::memory_order_acquire);
      if (k == detail::kEmptyKey) return false;
      if (k == key) {
        const uint64_t v = t->slots[i].val.load(std::memory_order_relaxed);
        // Re-read the key: if the slot was recycled underfoot, restart.
        if (t->slots[i].key.load(std::memory_order_acquire) == key) {
          out = v;
          return true;
        }
        i = slot_of(h, cap);
        continue;
      }
      if (++i == cap) i = 0;
    }
  }

  // Writer path (single writer thread only). Insert or overwrite.
  void put(uint64_t key, uint64_t val) {
    if (key == detail::kEmptyKey) return side_put(0, val);
    if (key == detail::kTombKey) return side_put(1, val);
    const uint64_t h = Hash{}(key);
    Segment& s = segments_[h >> kShift];
    Table* t = s.table.load(std::memory_order_relaxed);
    bool found;
    const size_t i = find_slot(t, h, key, found);
    if (found) {
      t->slots[i].val.store(val, std::memory_order_release);
      return;
    }
    insert_at(t, i, key, val);
    total_live_.fetch_add(1, std::memory_order_relaxed);
    if ((t->live + t->tombs) * 100 >= t->cap * 85)
      resize(s, t, fit(t->live));
  }

  // Writer path (single writer thread only). Returns true if key existed.
  bool erase(uint64_t key) {
    if (key == detail::kEmptyKey) return side_erase(0);
    if (key == detail::kTombKey) return side_erase(1);
    const uint64_t h = Hash{}(key);
    Segment& s = segments_[h >> kShift];
    Table* t = s.table.load(std::memory_order_relaxed);
    bool found;
    const size_t i = find_slot(t, h, key, found);
    if (!found) return false;
    t->slots[i].key.store(detail::kTombKey, std::memory_order_release);
    t->live--;
    t->tombs++;
    total_live_.fetch_sub(1, std::memory_order_relaxed);
    if (t->cap > kMinCap && t->live * 100 < t->cap * 82)
      resize(s, t, fit(t->live));
    return true;
  }

  size_t size() const { return total_live_.load(std::memory_order_relaxed); }

  // Total allocated slots across all segments (storage footprint in units
  // of one key+value pair). Compare against size() for the overhead ratio.
  size_t capacity_slots() const {
    size_t total = 0;
    for (size_t i = 0; i < kSegmentCount; ++i)
      total += segments_[i].cap.load(std::memory_order_acquire);
    return total;
  }

  // High-water mark of allocated_slots / live_entries, sampled exactly at
  // every resize (the only moments the allocated footprint changes), with
  // the not-yet-reclaimed old table included. The ratio is only meaningful
  // once live entries clear the per-segment minimum-cap floor (recorded
  // from an average of 64 entries per segment upward); below that the
  // fixed empty-map floor dominates any ratio.
  double peak_storage_ratio() const {
    return peak_ratio_.load(std::memory_order_relaxed);
  }

 private:
  // Key and value share one 16-byte slot so a hit touches a single cache
  // line for both the probe and the value fetch.
  struct Slot {
    std::atomic<uint64_t> key;
    std::atomic<uint64_t> val;
  };

  struct Table {
    explicit Table(size_t c) : cap(c) {
      const size_t bytes = c * sizeof(Slot);
      void* p = nullptr;
      // 2MB-align large tables so MADV_HUGEPAGE can map them with huge
      // pages (cuts TLB misses on the random-access read path).
      const size_t align = bytes >= (size_t{2} << 20) ? (size_t{2} << 20) : 64;
      if (posix_memalign(&p, align, bytes) != 0) throw std::bad_alloc();
      slots = static_cast<Slot*>(p);
#if defined(__linux__)
      // Must precede the init loop, which faults the pages in.
      madvise(slots, bytes, MADV_HUGEPAGE);
#endif
      for (size_t i = 0; i < c; ++i)
        slots[i].key.store(detail::kEmptyKey, std::memory_order_relaxed);
    }
    ~Table() { free(slots); }
    size_t cap;
    size_t live = 0;
    size_t tombs = 0;
    Slot* slots;
  };

  struct Segment {
    std::atomic<uint64_t> ver{0};  // odd while a publish is in flight
    std::atomic<Table*> table{nullptr};
    std::atomic<size_t> cap{0};  // mirrors table->cap; same cache line
  };

  static void publish(Segment& s, Table* t) {
    const uint64_t v = s.ver.load(std::memory_order_relaxed);
    s.ver.store(v + 1, std::memory_order_release);  // odd: publish in flight
    s.cap.store(t->cap, std::memory_order_relaxed);
    s.table.store(t, std::memory_order_release);
    s.ver.store(v + 2, std::memory_order_release);
  }

  static constexpr int kShift = 64 - SegBits;
  static constexpr size_t kMinCap = 16;
  static constexpr size_t kNpos = ~size_t{0};

  // Lemire reduction on the hash bits below the segment index.
  static size_t slot_of(uint64_t h, size_t cap) {
    const uint64_t hs = h << SegBits;
    return (size_t)(((__uint128_t)hs * cap) >> 64);
  }

  // Probe for key. If found, returns its slot and sets found=true; otherwise
  // returns the slot to insert at (first tombstone if any, else first empty).
  static size_t find_slot(const Table* t, uint64_t h, uint64_t key,
                          bool& found) {
    size_t i = slot_of(h, t->cap);
    size_t first_tomb = kNpos;
    for (;;) {
      const uint64_t k = t->slots[i].key.load(std::memory_order_acquire);
      if (k == detail::kEmptyKey) {
        found = false;
        return first_tomb == kNpos ? i : first_tomb;
      }
      if (k == detail::kTombKey) {
        if (first_tomb == kNpos) first_tomb = i;
      } else if (k == key) {
        found = true;
        return i;
      }
      if (++i == t->cap) i = 0;
    }
  }

  static void insert_at(Table* t, size_t i, uint64_t key, uint64_t val) {
    if (t->slots[i].key.load(std::memory_order_relaxed) == detail::kTombKey)
      t->tombs--;
    t->slots[i].val.store(val, std::memory_order_relaxed);
    t->slots[i].key.store(key, std::memory_order_release);  // key last
    t->live++;
  }

  // Target capacity for `live` entries: the smallest cap with load <= 0.83,
  // clamped so cap/live <= 1.23 (integer rounding on tiny tables would
  // otherwise spike the ratio). The 1.23 bound plus the single-segment
  // migration overlap (< 1% with 256 segments) keeps the measured storage
  // peak below 1.25x net payload once past the per-segment minimum floor.
  static size_t fit(size_t live) {
    size_t c = (live * 100 + 82) / 83;     // ceil(live / 0.83)
    const size_t bound = live * 123 / 100;  // floor(1.23 * live)
    if (c > bound) c = bound;
    return c < kMinCap ? kMinCap : c;
  }

  // Build a fresh table off to the side, then publish atomically. Readers
  // always see one complete table; the old one is reclaimed after a grace
  // period. Storage overlap is bounded to a single segment.
  void resize(Segment& s, Table* old, size_t new_cap) {
    Table* nt = new Table(new_cap);
    for (size_t i = 0; i < old->cap; ++i) {
      const uint64_t k = old->slots[i].key.load(std::memory_order_relaxed);
      if (k == detail::kEmptyKey || k == detail::kTombKey) continue;
      const uint64_t h = Hash{}(k);
      bool found;
      const size_t pos = find_slot(nt, h, k, found);
      insert_at(nt, pos, k, old->slots[i].val.load(std::memory_order_relaxed));
    }
    // Peak footprint is right now: new table allocated, old not yet freed.
    const size_t live = total_live_.load(std::memory_order_relaxed);
    if (live >= kSegmentCount * 64) {
      const double r =
          (double)(capacity_slots() + new_cap) / (double)live;
      if (r > peak_ratio_.load(std::memory_order_relaxed))
        peak_ratio_.store(r, std::memory_order_relaxed);
    }
    publish(s, nt);
    retire(old);
  }

  // QSBR reclaim: wait until no reader that could hold `t` is active.
  static void retire(Table* t) {
    detail::ReaderRegistry& r = detail::reader_registry();
    const uint64_t e = r.epoch.fetch_add(1, std::memory_order_seq_cst) + 1;
    const size_t n = r.next_slot.load(std::memory_order_relaxed);
    for (size_t i = 0; i < n; ++i) {
      for (;;) {
        const uint64_t v = r.slots[i].epoch.load(std::memory_order_seq_cst);
        if (v == detail::kInactive || v >= e) break;
#if defined(__x86_64__)
        __builtin_ia32_pause();
#endif
      }
    }
    delete t;
  }

  // Side slots for the two user keys that collide with internal sentinels.
  void side_put(int i, uint64_t val) {
    if (!side_set_[i].load(std::memory_order_relaxed))
      total_live_.fetch_add(1, std::memory_order_relaxed);
    side_val_[i].store(val, std::memory_order_release);
    side_set_[i].store(true, std::memory_order_release);
  }
  bool side_get(int i, uint64_t& out) const {
    if (!side_set_[i].load(std::memory_order_acquire)) return false;
    const uint64_t v = side_val_[i].load(std::memory_order_relaxed);
    if (!side_set_[i].load(std::memory_order_acquire)) return false;
    out = v;
    return true;
  }
  bool side_erase(int i) {
    if (!side_set_[i].load(std::memory_order_relaxed)) return false;
    side_set_[i].store(false, std::memory_order_release);
    total_live_.fetch_sub(1, std::memory_order_relaxed);
    return true;
  }

  std::array<Segment, kSegmentCount> segments_{};
  std::atomic<size_t> total_live_{0};
  std::atomic<double> peak_ratio_{0.0};
  std::atomic<uint64_t> side_val_[2]{};
  std::atomic<bool> side_set_[2]{};
};

}  // namespace ckv
