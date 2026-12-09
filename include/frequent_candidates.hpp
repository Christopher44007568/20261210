#ifndef FREQUENT_CANDIDATES_HPP
#define FREQUENT_CANDIDATES_HPP

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <vector>

namespace fcs {

class SplitMix64Hash {
public:
    size_t operator()(uint64_t value) const noexcept {
        value += 0x9e3779b97f4a7c15ULL;
        value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
        value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
        return static_cast<size_t>(value ^ (value >> 31));
    }
};

struct HeapNode {
    uint64_t tick;
    uint32_t slot;
};

struct HeapOrder {
    bool operator()(const HeapNode& left, const HeapNode& right) const noexcept {
        if (left.tick != right.tick) {
            return left.tick > right.tick;
        }
        return left.slot > right.slot;
    }
};

template <typename Key>
struct SnapshotEntry {
    Key key;
    uint64_t count;
};

template <typename Key, typename Hash = std::hash<Key>>
class MisraGriesSummary {
private:
    struct Slot {
        Key key{};
        uint64_t tick = 0;
        bool used = false;
    };

    struct WeightedRecord {
        Key key;
        uint64_t weight;
    };

    uint32_t capacity_;
    std::vector<Slot> slots_;
    std::vector<uint32_t> free_slots_;
    std::vector<HeapNode> heap_;
    std::unordered_map<Key, uint32_t, Hash> index_;
    uint64_t decrement_rounds_ = 0;
    uint64_t total_updates_ = 0;
    uint32_t active_slots_ = 0;

    void push_heap_node(uint32_t slot) {
        heap_.push_back(HeapNode{slots_[slot].tick, slot});
        std::push_heap(heap_.begin(), heap_.end(), HeapOrder{});
    }

    void pop_heap_root() {
        std::pop_heap(heap_.begin(), heap_.end(), HeapOrder{});
        heap_.pop_back();
    }

    uint32_t minimum_valid_slot() {
        while (!heap_.empty()) {
            const HeapNode front = heap_.front();
            const Slot& candidate = slots_[front.slot];
            if (candidate.used && candidate.tick == front.tick) {
                return front.slot;
            }

            pop_heap_root();
            if (candidate.used) {
                push_heap_node(front.slot);
            }
        }

        for (uint32_t slot = 0; slot < capacity_; ++slot) {
            if (slots_[slot].used) {
                push_heap_node(slot);
            }
        }
        return heap_.front().slot;
    }

    void insert_slot(const Key& key, uint64_t tick) {
        uint32_t slot = free_slots_.back();
        free_slots_.pop_back();

        slots_[slot].key = key;
        slots_[slot].tick = tick;
        slots_[slot].used = true;
        index_.emplace(slots_[slot].key, slot);
        ++active_slots_;
        push_heap_node(slot);
    }

    void erase_slot(uint32_t slot) {
        index_.erase(slots_[slot].key);
        slots_[slot].used = false;
        slots_[slot].key = Key{};
        slots_[slot].tick = 0;
        free_slots_.push_back(slot);
        --active_slots_;
    }

    static void reduce_weighted_records(std::vector<WeightedRecord>& records, uint32_t target) {
        while (records.size() > target) {
            uint64_t minimum_weight = std::numeric_limits<uint64_t>::max();
            for (const WeightedRecord& record : records) {
                minimum_weight = std::min(minimum_weight, record.weight);
            }

            for (WeightedRecord& record : records) {
                record.weight -= minimum_weight;
            }
            records.erase(
                std::remove_if(records.begin(), records.end(),
                               [](const WeightedRecord& record) { return record.weight == 0; }),
                records.end());
        }
    }

public:
    explicit MisraGriesSummary(uint32_t capacity)
        : capacity_(capacity), slots_(capacity) {
        if (capacity == 0) {
            throw std::invalid_argument("candidate capacity must be positive");
        }

        free_slots_.reserve(capacity);
        for (uint32_t slot = 0; slot < capacity; ++slot) {
            free_slots_.push_back(capacity - 1 - slot);
        }

        heap_.reserve(capacity);
        index_.max_load_factor(0.7f);
        index_.reserve(static_cast<size_t>(capacity) * 2 + 1);
    }

    MisraGriesSummary(const MisraGriesSummary&) = delete;
    MisraGriesSummary& operator=(const MisraGriesSummary&) = delete;

    void reset() {
        index_.clear();
        heap_.clear();
        free_slots_.clear();
        for (uint32_t slot = 0; slot < capacity_; ++slot) {
            slots_[slot] = Slot{};
            free_slots_.push_back(capacity_ - 1 - slot);
        }
        decrement_rounds_ = 0;
        total_updates_ = 0;
        active_slots_ = 0;
    }

    void add(const Key& key) {
        ++total_updates_;

        auto existing = index_.find(key);
        if (existing != index_.end()) {
            ++slots_[existing->second].tick;
            return;
        }

        if (active_slots_ < capacity_) {
            insert_slot(key, decrement_rounds_ + 1);
            return;
        }

        ++decrement_rounds_;
        while (active_slots_ > 0) {
            uint32_t slot = minimum_valid_slot();
            if (slots_[slot].tick > decrement_rounds_) {
                break;
            }

            pop_heap_root();
            erase_slot(slot);
        }
    }

    void add_batch(const Key* keys, size_t count) {
        for (size_t index = 0; index < count; ++index) {
            add(keys[index]);
        }
    }

    void merge_from(const MisraGriesSummary& other) {
        std::unordered_map<Key, uint64_t, Hash> combined;
        combined.max_load_factor(0.7f);
        combined.reserve(static_cast<size_t>(active_slots_ + other.active_slots_) * 2 + 1);

        auto collect = [&](const MisraGriesSummary& source) {
            for (uint32_t slot = 0; slot < source.capacity_; ++slot) {
                if (source.slots_[slot].used) {
                    const uint64_t count = source.slots_[slot].tick - source.decrement_rounds_;
                    combined[source.slots_[slot].key] += count;
                }
            }
        };

        collect(*this);
        collect(other);

        std::vector<WeightedRecord> records;
        records.reserve(combined.size());
        for (auto& entry : combined) {
            records.push_back(WeightedRecord{std::move(entry.first), entry.second});
        }
        reduce_weighted_records(records, capacity_);

        const uint64_t merged_total = total_updates_ + other.total_updates_;
        reset();
        total_updates_ = merged_total;

        for (const WeightedRecord& record : records) {
            insert_slot(record.key, record.weight);
        }
    }

    std::vector<SnapshotEntry<Key>> snapshot() const {
        std::vector<SnapshotEntry<Key>> result;
        result.reserve(active_slots_);
        for (uint32_t slot = 0; slot < capacity_; ++slot) {
            if (slots_[slot].used) {
                result.push_back(SnapshotEntry<Key>{
                    slots_[slot].key,
                    slots_[slot].tick - decrement_rounds_,
                });
            }
        }

        std::sort(result.begin(), result.end(),
                  [](const SnapshotEntry<Key>& left, const SnapshotEntry<Key>& right) {
                      if (left.count != right.count) {
                          return left.count > right.count;
                      }
                      return left.key < right.key;
                  });
        return result;
    }

    uint64_t total_updates() const noexcept {
        return total_updates_;
    }

    uint32_t capacity() const noexcept {
        return capacity_;
    }

    uint32_t candidate_count() const noexcept {
        return active_slots_;
    }

    uint64_t error_bound() const noexcept {
        return (total_updates_ + capacity_) / (static_cast<uint64_t>(capacity_) + 1);
    }

    size_t state_bytes() const {
        size_t result = sizeof(*this);
        result += slots_.capacity() * sizeof(Slot);
        result += free_slots_.capacity() * sizeof(uint32_t);
        result += heap_.capacity() * sizeof(HeapNode);
        result += index_.bucket_count() * sizeof(void*);
        result += static_cast<size_t>(index_.size()) * 48;

        if constexpr (std::is_same_v<Key, std::string>) {
            for (const Slot& slot : slots_) {
                if (slot.used) {
                    result += slot.key.capacity();
                }
            }
        }
        return result;
    }
};

}  // namespace fcs

#endif
