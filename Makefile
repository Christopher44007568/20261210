CC ?= cc
CFLAGS ?= -std=c11 -O3 -Wall -Wextra -Wpedantic -Wshadow -Wconversion \
          -Iinclude -Isrc -Itools
LDFLAGS ?=
LDLIBS := -l:libz.so.1

BUILD := build
ARTIFACTS := artifacts
CORE_OBJ := $(BUILD)/gzflow.o
LIB := $(BUILD)/libgzflow.a
CLI := $(BUILD)/gzflow
TEST_BIN := $(BUILD)/test_gzflow
BENCH_BIN := $(BUILD)/gzflow_bench

.PHONY: all clean test bench sanitize

all: $(LIB) $(CLI) $(TEST_BIN) $(BENCH_BIN)

$(BUILD):
	mkdir -p $(BUILD) $(ARTIFACTS)

$(CORE_OBJ): src/gzflow.c include/gzflow.h src/gzflow_zlib.h | $(BUILD)
	$(CC) $(CFLAGS) -c src/gzflow.c -o $@

$(LIB): $(CORE_OBJ)
	ar rcs $@ $^

$(CLI): src/gzflow_cli.c $(CORE_OBJ) include/gzflow.h | $(BUILD)
	$(CC) $(CFLAGS) src/gzflow_cli.c $(CORE_OBJ) $(LDFLAGS) $(LDLIBS) -o $@

$(TEST_BIN): tests/test_gzflow.c $(CORE_OBJ) include/gzflow.h \
             tools/gzflow_fixture.h | $(BUILD)
	$(CC) $(CFLAGS) tests/test_gzflow.c $(CORE_OBJ) $(LDFLAGS) $(LDLIBS) -o $@

$(BENCH_BIN): bench/gzflow_bench.c $(CORE_OBJ) include/gzflow.h \
              tools/gzflow_fixture.h | $(BUILD)
	$(CC) $(CFLAGS) bench/gzflow_bench.c $(CORE_OBJ) $(LDFLAGS) $(LDLIBS) -o $@

test: $(TEST_BIN)
	$(TEST_BIN) --report $(ARTIFACTS)/unit-report.json

bench: $(BENCH_BIN)
	$(BENCH_BIN) --bytes 67108864 --iterations 5 \
	  --report $(ARTIFACTS)/benchmark-report.json

sanitize:
	$(CC) -std=c11 -O1 -g -Wall -Wextra -Wpedantic -Wshadow \
	  -fsanitize=address,undefined -fno-omit-frame-pointer \
	  -Iinclude -Isrc -Itools tests/test_gzflow.c src/gzflow.c \
	  $(LDLIBS) -o $(BUILD)/test_gzflow_asan
	ASAN_OPTIONS=detect_leaks=1:abort_on_error=1 \
	  UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
	  $(BUILD)/test_gzflow_asan --report $(ARTIFACTS)/asan-report.json

clean:
	rm -rf $(BUILD)
