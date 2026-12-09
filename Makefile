.PHONY: all build test acceptance bench clean

all: build

build:
	./build.sh

test: build
	./build/test_segmented_scan

acceptance: build
	./scripts/run_acceptance.sh

bench: build
	./build/bench_segmented_scan --dtype float64 --layout balanced \
		--elements 1048576 --segments 256 --threads 8 \
		--warmup 7 --repeats 31 --min-speedup 10 \
		--json-out artifacts/benchmark_float64.json

clean:
	rm -rf build
