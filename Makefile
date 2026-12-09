PYTHON ?= python3

.PHONY: build test native bench clean

build:
	$(PYTHON) build.py

test: build
	$(PYTHON) -m pytest tests/ -q

native:
	$(CXX) -O2 -std=c++17 -Wall -Wextra -I src tests/test_kernel_native.cpp \
		-o /tmp/plan2rgb_kernel_test
	/tmp/plan2rgb_kernel_test

bench: build
	$(PYTHON) bench/benchmark.py

clean:
	rm -f plan2rgb/_plan2rgb.so
