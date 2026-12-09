CC ?= cc
AR ?= ar

CPPFLAGS ?= -Iinclude -D_POSIX_C_SOURCE=200809L -D_FILE_OFFSET_BITS=64
CFLAGS ?= -O3 -std=c11 -Wall -Wextra -Wpedantic -Wshadow
LDFLAGS ?=

BUILD := build
LIB_STATIC := $(BUILD)/libcrc32c_stream.a
LIB_SHARED := $(BUILD)/libcrc32c_stream.so
LIB_SO_MAJOR := $(BUILD)/libcrc32c_stream.so.1
LIB_SO_REAL := $(BUILD)/libcrc32c_stream.so.1.0.0
CLI := $(BUILD)/crc32c
TEST := $(BUILD)/test_crc32c
TEST_TABLE := $(BUILD)/test_crc32c_table
BENCH := $(BUILD)/bench_crc32c
EXAMPLE := $(BUILD)/stream_example

CORE_SRC := src/crc32c.c
HEADERS := include/crc32c_stream.h src/crc32c_table.h

.PHONY: generate-table

generate-table: src/crc32c_table.h

src/crc32c_table.h: scripts/generate_crc32c_table.py
	python3 scripts/generate_crc32c_table.py

.PHONY: all lib static shared cli test test-table bench benchmark example integration check clean format-check

all: lib cli test bench example

$(BUILD):
	mkdir -p $(BUILD) artifacts

$(BUILD)/crc32c.o: $(CORE_SRC) $(HEADERS) Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(BUILD)/crc32c_pic.o: $(CORE_SRC) $(HEADERS) Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -fPIC -c $< -o $@

lib: $(LIB_STATIC) $(LIB_SHARED)

static: $(LIB_STATIC)

shared: $(LIB_SHARED)

$(LIB_STATIC): $(BUILD)/crc32c.o
	$(AR) rcs $@ $<

$(LIB_SO_REAL): $(BUILD)/crc32c_pic.o
	$(CC) $(LDFLAGS) -shared -Wl,-soname,libcrc32c_stream.so.1 -o $@ $<

$(LIB_SHARED): $(LIB_SO_REAL)
	ln -sf libcrc32c_stream.so.1.0.0 $@
	ln -sf libcrc32c_stream.so.1.0.0 $(LIB_SO_MAJOR)

cli: $(CLI)

$(CLI): src/crc32c_cli.c $(CORE_SRC) include/crc32c_stream.h $(HEADERS) Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) $< $(CORE_SRC) -o $@

test: $(TEST) $(TEST_TABLE)
	$(TEST)
	$(TEST_TABLE)

$(TEST): tests/test_crc32c.c $(CORE_SRC) include/crc32c_stream.h $(HEADERS) Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) $< $(CORE_SRC) -o $@

$(TEST_TABLE): tests/test_crc32c.c $(CORE_SRC) include/crc32c_stream.h $(HEADERS) Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -DCRC32C_NO_HARDWARE $(LDFLAGS) $< $(CORE_SRC) -o $@

bench: $(BENCH)

$(BENCH): src/bench_crc32c.c $(CORE_SRC) include/crc32c_stream.h $(HEADERS) Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) $< $(CORE_SRC) -o $@

example: $(EXAMPLE)

$(EXAMPLE): examples/stream_example.c $(LIB_STATIC) include/crc32c_stream.h Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(LIB_STATIC) -o $@

benchmark: $(BENCH)
	$(BENCH) --bytes 268435456 --iterations 5 --json artifacts/benchmark.json

integration: cli
	tests/integration.sh

check: all test integration
	$(BENCH) --bytes 268435456 --iterations 5 --required-gbps 5.0 --json artifacts/benchmark.json
	$(BENCH) --pattern all --bytes 67108864 --iterations 3 --required-gbps 0 --json artifacts/stress-benchmark.json

clean:
	rm -rf $(BUILD)
