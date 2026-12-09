#include "frequent_candidates.hpp"

#include <cstddef>
#include <cstdint>
#include <new>
#include <stdexcept>
#include <string>

using U64Summary = fcs::MisraGriesSummary<uint64_t, fcs::SplitMix64Hash>;
using BytesSummary = fcs::MisraGriesSummary<std::string>;

extern "C" {

const char* fcs_version(void) {
    return "frequent-candidates-1.0.0";
}

void* fcs_u64_new(uint32_t capacity) {
    try {
        return new U64Summary(capacity);
    } catch (...) {
        return nullptr;
    }
}

void fcs_u64_free(void* handle) {
    delete static_cast<U64Summary*>(handle);
}

void fcs_u64_reset(void* handle) {
    if (handle != nullptr) {
        static_cast<U64Summary*>(handle)->reset();
    }
}

int fcs_u64_update(void* handle, const uint64_t* keys, size_t count) {
    if (handle == nullptr || (keys == nullptr && count != 0)) {
        return -1;
    }
    try {
        static_cast<U64Summary*>(handle)->add_batch(keys, count);
        return 0;
    } catch (...) {
        return -2;
    }
}

uint64_t fcs_u64_total(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const U64Summary*>(handle)->total_updates();
}

uint32_t fcs_u64_capacity(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const U64Summary*>(handle)->capacity();
}

uint32_t fcs_u64_candidate_count(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const U64Summary*>(handle)->candidate_count();
}

uint64_t fcs_u64_error_bound(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const U64Summary*>(handle)->error_bound();
}

size_t fcs_u64_state_bytes(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const U64Summary*>(handle)->state_bytes();
}

size_t fcs_u64_snapshot(const void* handle, uint64_t* keys, uint64_t* counts, size_t capacity) {
    if (handle == nullptr) {
        return 0;
    }
    const auto snapshot = static_cast<const U64Summary*>(handle)->snapshot();
    const size_t copy_count = std::min(capacity, snapshot.size());
    for (size_t index = 0; index < copy_count; ++index) {
        if (keys != nullptr) {
            keys[index] = snapshot[index].key;
        }
        if (counts != nullptr) {
            counts[index] = snapshot[index].count;
        }
    }
    return snapshot.size();
}

int fcs_u64_merge(void* destination, const void* source) {
    if (destination == nullptr || source == nullptr) {
        return -1;
    }
    try {
        static_cast<U64Summary*>(destination)->merge_from(
            *static_cast<const U64Summary*>(source));
        return 0;
    } catch (...) {
        return -2;
    }
}

void* fcs_bytes_new(uint32_t capacity) {
    try {
        return new BytesSummary(capacity);
    } catch (...) {
        return nullptr;
    }
}

void fcs_bytes_free(void* handle) {
    delete static_cast<BytesSummary*>(handle);
}

void fcs_bytes_reset(void* handle) {
    if (handle != nullptr) {
        static_cast<BytesSummary*>(handle)->reset();
    }
}

int fcs_bytes_update(void* handle, const uint8_t* const* key_pointers,
                     const size_t* key_lengths, size_t count) {
    if (handle == nullptr || key_pointers == nullptr || key_lengths == nullptr) {
        return -1;
    }
    try {
        BytesSummary* summary = static_cast<BytesSummary*>(handle);
        for (size_t index = 0; index < count; ++index) {
            const uint8_t* pointer = key_pointers[index];
            const size_t length = key_lengths[index];
            if (pointer == nullptr && length != 0) {
                return -1;
            }
            std::string key(reinterpret_cast<const char*>(pointer), length);
            summary->add(key);
        }
        return 0;
    } catch (...) {
        return -2;
    }
}

uint64_t fcs_bytes_total(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const BytesSummary*>(handle)->total_updates();
}

uint32_t fcs_bytes_capacity(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const BytesSummary*>(handle)->capacity();
}

uint32_t fcs_bytes_candidate_count(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const BytesSummary*>(handle)->candidate_count();
}

uint64_t fcs_bytes_error_bound(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const BytesSummary*>(handle)->error_bound();
}

size_t fcs_bytes_state_bytes(const void* handle) {
    return handle == nullptr ? 0 : static_cast<const BytesSummary*>(handle)->state_bytes();
}

size_t fcs_bytes_key_bytes(const void* handle) {
    if (handle == nullptr) {
        return 0;
    }
    const auto snapshot = static_cast<const BytesSummary*>(handle)->snapshot();
    size_t total = 0;
    for (const auto& entry : snapshot) {
        total += entry.key.size();
    }
    return total;
}

size_t fcs_bytes_snapshot(const void* handle, char* key_buffer, size_t buffer_capacity,
                          size_t* key_lengths, size_t length_capacity,
                          uint64_t* counts, size_t count_capacity) {
    if (handle == nullptr) {
        return 0;
    }
    const auto snapshot = static_cast<const BytesSummary*>(handle)->snapshot();
    char* output = key_buffer;
    size_t used = 0;
    const size_t entry_count = snapshot.size();
    const size_t length_copy_count = std::min(length_capacity, entry_count);
    const size_t count_copy_count = std::min(count_capacity, entry_count);

    for (size_t index = 0; index < entry_count; ++index) {
        const std::string& key = snapshot[index].key;
        if (index < length_copy_count && key_lengths != nullptr) {
            key_lengths[index] = key.size();
        }
        if (index < count_copy_count && counts != nullptr) {
            counts[index] = snapshot[index].count;
        }
        if (output != nullptr) {
            if (used + key.size() > buffer_capacity) {
                return static_cast<size_t>(-1);
            }
            std::memcpy(output + used, key.data(), key.size());
            used += key.size();
        }
    }
    return entry_count;
}

int fcs_bytes_merge(void* destination, const void* source) {
    if (destination == nullptr || source == nullptr) {
        return -1;
    }
    try {
        static_cast<BytesSummary*>(destination)->merge_from(
            *static_cast<const BytesSummary*>(source));
        return 0;
    } catch (...) {
        return -2;
    }
}

}  // extern "C"
