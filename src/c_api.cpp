#include "paged_index_c.h"

#include "paged_index.hpp"

#include <cstring>
#include <new>
#include <string>

namespace {

struct ScanBridge {
    pi_scan_callback cb;
    void* user;
};

bool bridge_callback(const pi::Entry& e, void* ctx) {
    auto* bridge = static_cast<ScanBridge*>(ctx);
    pi_entry c_entry{e.key, e.value};
    return bridge->cb(bridge->user, &c_entry) == 0;
}

}  // namespace

extern "C" pi_index* pi_create(uint32_t page_capacity) {
    if (page_capacity < 2) return nullptr;
    try {
        pi::Config cfg;
        cfg.page_capacity = page_capacity;
        return reinterpret_cast<pi_index*>(new pi::PagedIndex(cfg));
    } catch (...) {
        return nullptr;
    }
}

extern "C" void pi_destroy(pi_index* index) {
    delete reinterpret_cast<pi::PagedIndex*>(index);
}

extern "C" int pi_put(pi_index* index, uint64_t key, uint64_t value) {
    if (index == nullptr) return PI_ERROR;
    try {
        return reinterpret_cast<pi::PagedIndex*>(index)->put(key, value) ? 1 : 0;
    } catch (...) {
        return PI_ERROR;
    }
}

extern "C" int pi_get(const pi_index* index, uint64_t key, uint64_t* out_value) {
    if (index == nullptr) return PI_ERROR;
    try {
        pi::Value v = 0;
        const bool found =
            reinterpret_cast<const pi::PagedIndex*>(index)->get(key, &v);
        // On miss the caller's *out_value is left untouched, matching the
        // C++ API contract.
        if (found && out_value != nullptr) *out_value = v;
        return found ? PI_FOUND : PI_MISSING;
    } catch (...) {
        return PI_ERROR;
    }
}

extern "C" int pi_erase(pi_index* index, uint64_t key) {
    if (index == nullptr) return PI_ERROR;
    try {
        return reinterpret_cast<pi::PagedIndex*>(index)->erase(key) ? 1 : 0;
    } catch (...) {
        return PI_ERROR;
    }
}

extern "C" uint64_t pi_size(const pi_index* index) {
    if (index == nullptr) return 0;
    try {
        return static_cast<uint64_t>(
            reinterpret_cast<const pi::PagedIndex*>(index)->size());
    } catch (...) {
        return 0;
    }
}

extern "C" uint64_t pi_scan_range(const pi_index* index, uint64_t lo, uint64_t hi,
                                 pi_scan_callback callback, void* user_data) {
    if (index == nullptr || callback == nullptr) return UINT64_MAX;
    try {
        ScanBridge bridge{callback, user_data};
        std::size_t visited = reinterpret_cast<const pi::PagedIndex*>(index)
                                  ->scan_range(lo, hi, [&](const pi::Entry& e) {
                                      return bridge_callback(e, &bridge);
                                  });
        return static_cast<uint64_t>(visited);
    } catch (...) {
        return UINT64_MAX;
    }
}

extern "C" int pi_verify(const pi_index* index, char* buf, size_t buf_size) {
    if (index == nullptr) return PI_ERROR;
    try {
        std::string report;
        const bool ok =
            reinterpret_cast<const pi::PagedIndex*>(index)->verify(&report);
        if (buf != nullptr && buf_size > 0) {
            std::size_t n = report.size();
            if (n >= buf_size) n = buf_size - 1;
            std::memcpy(buf, report.data(), n);
            buf[n] = '\0';
        }
        return ok ? 1 : 0;
    } catch (...) {
        return PI_ERROR;
    }
}

extern "C" const char* pi_version(void) { return "paged-index 1.0.0"; }
