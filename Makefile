CXX ?= g++

CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wpedantic -pthread
ARCH_FLAGS ?= -march=native
CPPFLAGS += -Iinclude
LDLIBS += -pthread

BUILD := build
LIB := $(BUILD)/libmaskattn.a
TEST_BIN := $(BUILD)/test_mask_attention
BENCH_BIN := $(BUILD)/bench_mask_attention
SAN_TEST := $(BUILD)/test_mask_attention_asan
BENCH_THREADS ?= $(shell nproc 2>/dev/null || echo 1)

CORE_SRC := src/mask_attention.cpp
CORE_OBJ := $(BUILD)/mask_attention.o

.PHONY: all test bench sanitize clean acceptance

all: $(LIB) $(TEST_BIN) $(BENCH_BIN)

$(BUILD):
	mkdir -p $(BUILD)

$(CORE_OBJ): $(CORE_SRC) include/maskattn/mask_attention.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) $(ARCH_FLAGS) $(CPPFLAGS) -c $(CORE_SRC) -o $@

$(LIB): $(CORE_OBJ)
	ar rcs $@ $<

$(TEST_BIN): tests/test_mask_attention.cpp $(LIB) include/maskattn/mask_attention.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) $(ARCH_FLAGS) $(CPPFLAGS) tests/test_mask_attention.cpp $(LIB) -o $@ $(LDLIBS)

$(BENCH_BIN): bench/bench_mask_attention.cpp $(LIB) include/maskattn/mask_attention.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) $(ARCH_FLAGS) $(CPPFLAGS) bench/bench_mask_attention.cpp $(LIB) -o $@ $(LDLIBS)

test: $(TEST_BIN)
	./$(TEST_BIN)

bench: $(BENCH_BIN)
	mkdir -p artifacts
	./$(BENCH_BIN) --mode compare --threads $(BENCH_THREADS) --warmup 3 --runs 11 \
		--json artifacts/benchmark.json --assert-gates=1

acceptance: all
	./$(TEST_BIN)
	python3 tools/acceptance.py

sanitize:
	mkdir -p $(BUILD)
	$(CXX) -std=c++17 -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer \
		-Wall -Wextra -Wpedantic -pthread -Iinclude \
		tests/test_mask_attention.cpp $(CORE_SRC) -o $(SAN_TEST)
	ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
		./$(SAN_TEST)

clean:
	rm -rf $(BUILD)
