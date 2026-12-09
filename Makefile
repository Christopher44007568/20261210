CXX ?= g++
CXXFLAGS ?= -O3 -march=native -std=c++17 -Wall -Wextra -pthread -Isrc

all: build/test_correctness build/bench

build:
	mkdir -p build

build/test_correctness: tests/test_correctness.cpp src/concurrent_map.h | build
	$(CXX) $(CXXFLAGS) -o $@ tests/test_correctness.cpp

build/bench: bench/bench.cpp src/concurrent_map.h | build
	$(CXX) $(CXXFLAGS) -o $@ bench/bench.cpp

test: build/test_correctness
	./build/test_correctness

bench: build/bench
	./build/bench

clean:
	rm -rf build

.PHONY: all test bench clean
