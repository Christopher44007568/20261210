CXX ?= g++
CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wpedantic -Iinclude
LDFLAGS ?=

BUILD := build
LIB := $(BUILD)/libturtle_stream.a
CLI := $(BUILD)/turtle-stream
TEST := $(BUILD)/test_turtle
BENCH := $(BUILD)/bench_turtle

CORE_OBJ := $(BUILD)/turtle.o
CLI_OBJ := $(BUILD)/main.o
TEST_OBJ := $(BUILD)/test_turtle.o
BENCH_OBJ := $(BUILD)/bench_turtle.o

.PHONY: all clean test bench asan

all: $(CLI) $(TEST) $(BENCH)

$(BUILD):
	mkdir -p $(BUILD)

$(CORE_OBJ): src/turtle.cpp include/turtle_stream/turtle.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c src/turtle.cpp -o $@

$(LIB): $(CORE_OBJ)
	ar rcs $@ $<

$(CLI_OBJ): src/main.cpp include/turtle_stream/turtle.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c src/main.cpp -o $@

$(CLI): $(CLI_OBJ) $(CORE_OBJ)
	$(CXX) $(CXXFLAGS) $^ -o $@ $(LDFLAGS)

$(TEST_OBJ): tests/test_turtle.cpp include/turtle_stream/turtle.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c tests/test_turtle.cpp -o $@

$(TEST): $(TEST_OBJ) $(CORE_OBJ)
	$(CXX) $(CXXFLAGS) $^ -o $@ $(LDFLAGS)

$(BENCH_OBJ): bench/bench_turtle.cpp include/turtle_stream/turtle.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c bench/bench_turtle.cpp -o $@

$(BENCH): $(BENCH_OBJ) $(CORE_OBJ)
	$(CXX) $(CXXFLAGS) $^ -o $@ $(LDFLAGS)

test: $(TEST)
	$(TEST)

bench: $(BENCH)
	$(BENCH) --bytes 268435456 --chunk 65536 --runs 5 --report artifacts/benchmark-report.json

asan:
	$(CXX) -std=c++17 -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -Iinclude \
		tests/test_turtle.cpp src/turtle.cpp -o $(BUILD)/test_turtle_asan
	ASAN_OPTIONS=detect_leaks=1:abort_on_error=1 UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
		$(BUILD)/test_turtle_asan

clean:
	rm -rf $(BUILD)
