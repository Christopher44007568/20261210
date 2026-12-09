CC ?= cc
CFLAGS ?= -O2 -g -std=c11 -Wall -Wextra -Wpedantic -Wshadow
CPPFLAGS ?= -Iinclude -D_POSIX_C_SOURCE=200809L

BUILD_DIR := build
LIB_SRC := src/jpeg_scan.c
HEADER := include/jpegscan/jpeg_scan.h

CLI := $(BUILD_DIR)/jpegscan
TEST_BIN := $(BUILD_DIR)/test_jpeg_scan
BENCH_BIN := $(BUILD_DIR)/bench_jpeg_scan
SAN_TEST_BIN := $(BUILD_DIR)/test_jpeg_scan_sanitize

.PHONY: all test bench sanitize clean fixtures check

all: $(CLI) $(TEST_BIN) $(BENCH_BIN)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(CLI): src/cli.c $(LIB_SRC) $(HEADER) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $(CPPFLAGS) $(<) $(LIB_SRC) -o $(@)

$(TEST_BIN): tests/test_jpeg_scan.c $(LIB_SRC) $(HEADER) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $(CPPFLAGS) $(<) $(LIB_SRC) -o $(@)

$(BENCH_BIN): benchmarks/bench_jpeg_scan.c $(LIB_SRC) $(HEADER) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $(CPPFLAGS) -O3 -march=native $(<) $(LIB_SRC) -o $(@)

$(SAN_TEST_BIN): tests/test_jpeg_scan.c $(LIB_SRC) $(HEADER) | $(BUILD_DIR)
	$(CC) -O1 -g -std=c11 -Wall -Wextra -Wpedantic -Wshadow \
		-fsanitize=address,undefined -fno-omit-frame-pointer \
		$(CPPFLAGS) $(<) $(LIB_SRC) -o $(@)

fixtures:
	@if command -v go >/dev/null 2>&1; then \
		go run tools/gen_real_fixtures.go tests/fixtures; \
	elif [ -x /home/hj/go/bin/go ]; then \
		/home/hj/go/bin/go run tools/gen_real_fixtures.go tests/fixtures; \
	else \
		echo "Go not found; using committed fixtures if present"; \
	fi

test: $(TEST_BIN) fixtures
	./$(TEST_BIN)

bench: $(BENCH_BIN)
	./$(BENCH_BIN) --bytes "$${BENCH_BYTES:-67108864}" \
		--chunk-size "$${BENCH_CHUNK:-65536}" \
		--repeats "$${BENCH_REPEATS:-3}" \
		--require-mb-s "$${BENCH_MIN_MB_S:-300}"

sanitize: $(SAN_TEST_BIN) fixtures
	runtime_dir=$$(dirname "$$(readlink -f "$$($(CC) --print-file-name=libasan.so)")"); \
	LD_LIBRARY_PATH="$$runtime_dir:$${LD_LIBRARY_PATH:-}" \
	ASAN_OPTIONS=detect_leaks=1:abort_on_error=0 \
	UBSAN_OPTIONS=print_stacktrace=1 \
		./$(SAN_TEST_BIN)

check: all test bench
	@echo "jpegscan checks passed"

clean:
	rm -rf $(BUILD_DIR)
