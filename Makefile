CC ?= gcc
AR ?= ar
CFLAGS ?= -O2 -Wall -Wextra -Wpedantic
CFLAGS += -std=c11 -D_GNU_SOURCE
CPPFLAGS += -Iinclude
LDFLAGS ?=
LDLIBS ?=

BUILD := build
LIB := $(BUILD)/libpgframe.a
TEST_BIN := $(BUILD)/test_pgframe
BENCH_BIN := $(BUILD)/pgf_bench
ASAN_TEST_BIN := $(BUILD)/test_pgframe_asan

.PHONY: all test bench asan clean format

all: $(LIB) $(TEST_BIN) $(BENCH_BIN)

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/pgframe.o: src/pgframe.c include/pgframe/pgframe.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) -c $< -o $@

$(LIB): $(BUILD)/pgframe.o
	$(AR) rcs $@ $^

$(TEST_BIN): tests/test_pgframe.c $(LIB) | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) $< -L$(BUILD) $(LDFLAGS) -lpgframe $(LDLIBS) -o $@

$(BENCH_BIN): bench/pgf_bench.c $(LIB) | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) $< -L$(BUILD) $(LDFLAGS) -lpgframe $(LDLIBS) -o $@

test: $(TEST_BIN)
	$(TEST_BIN)

bench: $(BENCH_BIN)
	$(BENCH_BIN) --bytes 268435456 --report artifacts/benchmark-report.json

asan: $(ASAN_TEST_BIN)
	LD_LIBRARY_PATH="$(ASAN_RUNTIME_DIR):$$LD_LIBRARY_PATH" $(ASAN_TEST_BIN)

ASAN_RUNTIME_DIR := $(dir $(realpath $(shell $(CC) -print-file-name=libasan.so.8)))

$(ASAN_TEST_BIN): tests/test_pgframe.c src/pgframe.c include/pgframe/pgframe.h | $(BUILD)
	$(CC) -std=c11 -O1 -g -Wall -Wextra -Wpedantic -D_GNU_SOURCE \
		-fsanitize=address,undefined -fno-omit-frame-pointer \
		-Iinclude $< src/pgframe.c -o $@

clean:
	rm -rf $(BUILD)

format:
	@if command -v clang-format >/dev/null 2>&1; then \
		clang-format -i include/pgframe/pgframe.h src/pgframe.c tests/test_pgframe.c bench/pgf_bench.c; \
	else echo "clang-format not found"; fi
