# Paged ordered key-value page index — zero third-party dependencies.

CXX ?= g++
AR ?= ar

CXXSTD := -std=c++17
WARN := -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion
OPT ?= -O3
PTHREAD := -pthread

CPPFLAGS := -Iinclude -Itests
CXXFLAGS := $(CXXSTD) $(WARN) $(OPT) $(PTHREAD) $(CPPFLAGS)
SANITIZE_FLAGS := -O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined
TSAN_FLAGS := -O1 -g -fno-omit-frame-pointer -fsanitize=thread

BUILD := build
LIB_CORE := $(BUILD)/libpaged_index.a
LIB_SO := $(BUILD)/libpaged_index.so
CORE_OBJ := $(BUILD)/paged_index.o
CAPI_OBJ := $(BUILD)/c_api.o

TEST_CORE := $(BUILD)/test_core
TEST_CONC := $(BUILD)/test_concurrency
TEST_CAPI := $(BUILD)/test_c_api
BENCH := $(BUILD)/bench_p99
CLI := $(BUILD)/pi_cli

TEST_CORE_ASAN := $(BUILD)/test_core_asan
TEST_CONC_TSAN := $(BUILD)/test_concurrency_tsan

.PHONY: all lib so tests bench cli test test-core test-conc test-capi \
        asan tsan clean acceptance sanitizers

all: lib so tests bench cli

$(BUILD):
	mkdir -p $(BUILD) artifacts

$(CORE_OBJ): src/paged_index.cpp include/paged_index.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c src/paged_index.cpp -o $@

$(CAPI_OBJ): src/c_api.cpp include/paged_index_c.h include/paged_index.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c src/c_api.cpp -o $@

$(BUILD)/paged_index_pic.o: src/paged_index.cpp include/paged_index.hpp | $(BUILD)
	$(CXX) $(CXXSTD) $(WARN) -O3 -fPIC $(PTHREAD) $(CPPFLAGS) -c $< -o $@

$(BUILD)/c_api_pic.o: src/c_api.cpp include/paged_index_c.h include/paged_index.hpp | $(BUILD)
	$(CXX) $(CXXSTD) $(WARN) -O3 -fPIC $(PTHREAD) $(CPPFLAGS) -c $< -o $@

lib: $(LIB_CORE)

$(LIB_CORE): $(CORE_OBJ)
	$(AR) rcs $@ $^

so: $(LIB_SO)

$(LIB_SO): $(BUILD)/paged_index_pic.o $(BUILD)/c_api_pic.o
	$(CXX) -shared -Wl,-soname,libpaged_index.so -o $@ $^ $(PTHREAD)

tests: $(TEST_CORE) $(TEST_CONC) $(TEST_CAPI)

$(TEST_CORE): tests/test_core.cpp $(CORE_OBJ) tests/test_common.hpp \
		tests/test_framework.hpp include/paged_index.hpp
	$(CXX) $(CXXFLAGS) tests/test_core.cpp $(CORE_OBJ) -o $@

$(TEST_CONC): tests/test_concurrency.cpp $(CORE_OBJ) tests/test_common.hpp \
		tests/test_framework.hpp include/paged_index.hpp
	$(CXX) $(CXXFLAGS) tests/test_concurrency.cpp $(CORE_OBJ) -o $@

$(TEST_CAPI): tests/test_c_api.cpp $(CAPI_OBJ) $(CORE_OBJ) \
		tests/test_framework.hpp include/paged_index_c.h include/paged_index.hpp
	$(CXX) $(CXXFLAGS) tests/test_c_api.cpp $(CAPI_OBJ) $(CORE_OBJ) -o $@

bench: $(BENCH)

$(BENCH): bench/bench_p99.cpp $(CORE_OBJ) tests/test_common.hpp \
		include/paged_index.hpp
	$(CXX) $(CXXFLAGS) bench/bench_p99.cpp $(CORE_OBJ) -o $@

cli: $(CLI)

$(CLI): src/pi_cli.cpp $(CORE_OBJ) include/paged_index.hpp
	$(CXX) $(CXXFLAGS) src/pi_cli.cpp $(CORE_OBJ) -o $@

test: test-core test-conc test-capi

test-core: $(TEST_CORE)
	$(TEST_CORE)

test-conc: $(TEST_CONC)
	$(TEST_CONC)

test-capi: $(TEST_CAPI)
	$(TEST_CAPI)

# Sanitizer builds (used by scripts/run_sanitizers.sh).
$(TEST_CORE_ASAN): tests/test_core.cpp src/paged_index.cpp \
		tests/test_common.hpp tests/test_framework.hpp include/paged_index.hpp
	$(CXX) $(CXXSTD) $(WARN) $(SANITIZE_FLAGS) $(PTHREAD) $(CPPFLAGS) \
		tests/test_core.cpp src/paged_index.cpp -o $@

$(TEST_CONC_TSAN): tests/test_concurrency.cpp src/paged_index.cpp \
		tests/test_common.hpp tests/test_framework.hpp include/paged_index.hpp
	$(CXX) $(CXXSTD) $(WARN) $(TSAN_FLAGS) $(PTHREAD) $(CPPFLAGS) \
		tests/test_concurrency.cpp src/paged_index.cpp -o $@

asan: $(TEST_CORE_ASAN)
	ASAN_OPTIONS=detect_leaks=1 $(TEST_CORE_ASAN)

tsan: $(TEST_CONC_TSAN)
	PI_STRESS_FAST=1 TSAN_OPTIONS=halt_on_error=1 $(TEST_CONC_TSAN)

clean:
	rm -rf $(BUILD)

acceptance:
	./run_acceptance.sh

sanitizers:
	./scripts/run_sanitizers.sh
