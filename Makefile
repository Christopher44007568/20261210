CC ?= cc
AR ?= ar
CFLAGS ?= -std=c11 -O3 -Wall -Wextra -Wpedantic
CPPFLAGS ?= -Iinclude

BUILD := build
CORE_OBJECT := $(BUILD)/lz4frame.o
LIBRARY := $(BUILD)/liblz4frame.a
CLI := $(BUILD)/lz4frame
TEST_BIN := $(BUILD)/test_lz4frame
BENCH_BIN := $(BUILD)/lz4frame_bench

.PHONY: all test bench check clean corpus

all: $(LIBRARY) $(CLI) $(TEST_BIN) $(BENCH_BIN)

$(BUILD):
	mkdir -p $(BUILD) artifacts

$(BUILD)/%.o: src/%.c include/lz4frame.h src/xxh32.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) -c $< -o $@

$(LIBRARY): $(CORE_OBJECT)
	$(AR) rcs $@ $^

$(CLI): src/lz4frame_cli.c $(CORE_OBJECT) | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) $< $(CORE_OBJECT) -o $@

$(TEST_BIN): tests/test_lz4frame.c $(CORE_OBJECT) \
	    include/lz4frame.h tools/lz4_fixture.h src/xxh32.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) $< $(CORE_OBJECT) -o $@

$(BENCH_BIN): bench/lz4frame_bench.c $(CORE_OBJECT) \
	     include/lz4frame.h tools/lz4_fixture.h src/xxh32.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) $< $(CORE_OBJECT) -o $@

test: $(TEST_BIN)
	./$(TEST_BIN) --report artifacts/acceptance-report.json

check: test

bench: $(BENCH_BIN)
	./$(BENCH_BIN) --bytes 67108864 --iterations 5 \
	  --report artifacts/benchmark-report.json

corpus:
	LZ4="$${LZ4:-lz4}" bash scripts/generate_corpus.sh

clean:
	rm -rf $(BUILD)
