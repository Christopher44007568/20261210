# Convenience wrapper around build.sh (use ./build.sh directly if preferred).
CXX ?= g++
BUILD := build

.PHONY: all lib test bench acceptance clean

all: lib acceptance bench

lib:
	./build.sh

acceptance: $(BUILD)/conv2d_acceptance

bench: $(BUILD)/conv2d_bench

$(BUILD)/conv2d_acceptance: tests/acceptance.cpp src/conv2d.cpp \
		include/conv2d/conv2d.h src/conv2d_core.hpp src/reference.hpp
	./build.sh

$(BUILD)/conv2d_bench: tests/bench.cpp src/conv2d.cpp \
		include/conv2d/conv2d.h src/conv2d_core.hpp src/reference.hpp
	./build.sh

test: acceptance
	$(BUILD)/conv2d_acceptance --report artifacts/acceptance-report.json
	python3 python/tests/test_wrapper.py

run-bench: bench
	$(BUILD)/conv2d_bench --json artifacts/benchmark-report.json

clean:
	rm -rf $(BUILD)
