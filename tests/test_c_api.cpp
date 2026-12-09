// C ABI contract tests (driven exactly like a foreign-language harness).
#include "paged_index_c.h"

#include "test_framework.hpp"

#include <cstring>
#include <vector>

namespace {

struct ScanCtx {
    std::vector<uint64_t>* keys;
    int fail_order;
    uint64_t last;
};

int collect_cb(void* user_data, const pi_entry* e) {
    auto* ctx = static_cast<ScanCtx*>(user_data);
    if (!ctx->keys->empty() && e->key <= ctx->last) ctx->fail_order = 1;
    ctx->last = e->key;
    ctx->keys->push_back(e->key);
    return 0;
}

int stop_after_3(void* user_data, const pi_entry*) {
    auto* count = static_cast<int*>(user_data);
    ++*count;
    return *count >= 3 ? 1 : 0;
}

}  // namespace

PI_TEST(c_api_basic_and_empty) {
    PI_CHECK(pi_create(1) == nullptr);  // capacity below minimum
    pi_index* idx = pi_create(4);
    PI_CHECK(idx != nullptr);
    PI_CHECK_EQ(pi_size(idx), 0ULL);
    uint64_t v = 0xABCD;
    PI_CHECK_EQ(pi_get(idx, 1, &v), PI_MISSING);
    PI_CHECK_EQ(v, 0xABCDULL);
    PI_CHECK_EQ(pi_erase(idx, 1), 0);
    char report[512];
    PI_CHECK_EQ(pi_verify(idx, report, sizeof(report)), 1);
    PI_CHECK(std::strstr(report, "ok") != nullptr);
    pi_destroy(idx);
    PI_CHECK(std::strcmp(pi_version(), "paged-index 1.0.0") == 0);
}

PI_TEST(c_api_lifecycle_scan_stop) {
    pi_index* idx = pi_create(3);
    const uint64_t n = 5000;
    for (uint64_t i = 0; i < n; ++i) {
        PI_CHECK_EQ(pi_put(idx, i * 3, i ^ 0x5A5A), 1);
    }
    PI_CHECK_EQ(pi_size(idx), n);
    uint64_t v = 0;
    PI_CHECK_EQ(pi_get(idx, 3 * 1234, &v), PI_FOUND);
    PI_CHECK_EQ(v, 1234ULL ^ 0x5A5A);
    PI_CHECK_EQ(pi_get(idx, 3 * 1234 + 1, &v), PI_MISSING);

    ScanCtx ctx{new std::vector<uint64_t>(), 0, 0};
    const uint64_t visited = pi_scan_range(idx, 0, UINT64_MAX, collect_cb, &ctx);
    PI_CHECK_EQ(visited, n);
    PI_CHECK_EQ(ctx.keys->size(), n);
    PI_CHECK_EQ(ctx.fail_order, 0);
    for (uint64_t i = 0; i < n; ++i) PI_CHECK_EQ((*ctx.keys)[i], i * 3);
    delete ctx.keys;

    int stopped = 0;
    const uint64_t sv = pi_scan_range(idx, 0, UINT64_MAX, stop_after_3, &stopped);
    PI_CHECK_EQ(sv, 3ULL);
    PI_CHECK_EQ(stopped, 3);

    // Delete every key via the ABI and confirm empty + verify.
    for (uint64_t i = 0; i < n; ++i) PI_CHECK_EQ(pi_erase(idx, i * 3), 1);
    PI_CHECK_EQ(pi_size(idx), 0ULL);
    std::vector<uint64_t> empty;
    ScanCtx ectx{&empty, 0, 0};
    PI_CHECK_EQ(pi_scan_range(idx, 0, UINT64_MAX, collect_cb, &ectx), 0ULL);
    PI_CHECK_EQ(pi_verify(idx, nullptr, 0), 1);
    pi_destroy(idx);
}

PI_TEST(c_api_null_guards) {
    PI_CHECK_EQ(pi_put(nullptr, 1, 2), PI_ERROR);
    PI_CHECK_EQ(pi_get(nullptr, 1, nullptr), PI_ERROR);
    PI_CHECK_EQ(pi_erase(nullptr, 1), PI_ERROR);
    PI_CHECK_EQ(pi_size(nullptr), 0ULL);
    PI_CHECK_EQ(pi_scan_range(nullptr, 0, 10, nullptr, nullptr), UINT64_MAX);
    PI_CHECK_EQ(pi_verify(nullptr, nullptr, 0), PI_ERROR);
    pi_destroy(nullptr);  // must be safe
}

int main() { return pi_test::run_all("test_c_api"); }
