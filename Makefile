.PHONY: all build test quickstart bench benchmark sanitize clean

all: build

build:
	./scripts/build.sh

test: build
	./build/test_stable_partition

quickstart: build
	./build/quickstart

bench: benchmark

benchmark: build
	./build/bench_stable_partition \
	  --workload r32-heavy --warmup 3 --rounds 9 \
	  --json artifacts/benchmark-report.json

benchmark-matrix: build
	./scripts/run_benchmarks.sh

sanitize:
	./scripts/run_sanitizers.sh

clean:
	rm -rf build
