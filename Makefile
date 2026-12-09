CXX ?= g++
CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wpedantic -Iinclude

.PHONY: all build lib bench test acceptance clean

all: build

build: build/libfrequent_candidates.so build/freq_bench

build/libfrequent_candidates.so: src/c_api.cpp include/frequent_candidates.hpp
	mkdir -p build
	$(CXX) $(CXXFLAGS) -fPIC -shared src/c_api.cpp -o $@

build/freq_bench: src/bench.cpp include/frequent_candidates.hpp
	mkdir -p build
	$(CXX) $(CXXFLAGS) -O3 -march=native src/bench.cpp -o $@

lib: build/libfrequent_candidates.so

bench: build/freq_bench
	./build/freq_bench --n 10000000 --slots 512 --rounds 5 --json

test: build
	python3 -m unittest discover -s tests -v

acceptance: build
	python3 acceptance.py

clean:
	rm -rf build
