#pragma once

#include <cstdio>
#include <exception>
#include <functional>
#include <vector>

namespace pi_test {

struct Case {
    const char* name;
    std::function<void()> fn;
};

inline std::vector<Case>& cases() {
    static std::vector<Case> registry;
    return registry;
}

struct Registrar {
    Registrar(const char* name, std::function<void()> fn) {
        cases().push_back({name, std::move(fn)});
    }
};

struct Counters {
    long checks = 0;
    long failures = 0;
};

inline Counters& counters() {
    static Counters c;
    return c;
}

#define PI_CHECK(cond)                                                                 \
    do {                                                                               \
        ++::pi_test::counters().checks;                                                \
        if (!(cond)) {                                                                 \
            ++::pi_test::counters().failures;                                          \
            std::printf("    CHECK FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);     \
        }                                                                              \
    } while (0)

#define PI_CHECK_EQ(a, b)                                                              \
    do {                                                                               \
        auto pi_lhs_ = (a);                                                            \
        auto pi_rhs_ = (b);                                                            \
        ++::pi_test::counters().checks;                                                \
        if (!(pi_lhs_ == pi_rhs_)) {                                                   \
            ++::pi_test::counters().failures;                                          \
            std::printf("    CHECK EQ FAIL %s:%d: %s == %s\n", __FILE__, __LINE__,    \
                        #a, #b);                                                       \
        }                                                                              \
    } while (0)

#define PI_TEST(name)                                                                  \
    static void name();                                                                \
    static ::pi_test::Registrar registrar_##name(#name, name);                         \
    static void name()

inline int run_all(const char* suite) {
    std::printf("== %s: %zu cases ==\n", suite, cases().size());
    int failed_cases = 0;
    for (const auto& tc : cases()) {
        std::printf("[run] %s\n", tc.name);
        try {
            tc.fn();
        } catch (const std::exception& e) {
            ++failed_cases;
            ++counters().failures;
            std::printf("    EXCEPTION: %s\n", e.what());
        } catch (...) {
            ++failed_cases;
            ++counters().failures;
            std::printf("    UNKNOWN EXCEPTION\n");
        }
    }
    std::printf("== %s summary: checks=%ld failures=%ld failed_cases=%d ==\n",
                suite, counters().checks, counters().failures, failed_cases);
    return (counters().failures == 0 && failed_cases == 0) ? 0 : 1;
}

}  // namespace pi_test
