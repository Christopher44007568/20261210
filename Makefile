CXX ?= g++
CXXFLAGS ?= -O3 -std=c++17 -Wall -Wextra -pthread
CPPFLAGS += -Iinclude

.PHONY: all test bench clean

all: build/test_correctness build/benchmark

build:
	mkdir -p build

build/test_correctness: tests/test_correctness.cpp include/orderstat/select.hpp | build
	$(CXX) $(CXXFLAGS) $(CPPFLAGS) $< -o $@

build/benchmark: bench/benchmark.cpp include/orderstat/select.hpp | build
	$(CXX) $(CXXFLAGS) $(CPPFLAGS) $< -o $@

test: build/test_correctness
	./build/test_correctness

bench: build/benchmark
	./build/benchmark

clean:
	rm -rf build
