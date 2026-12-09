CXX ?= g++
CXXFLAGS ?= -std=c++17 -O3 -march=native -Wall -Wextra -Wpedantic -pipe -pthread
LDFLAGS ?= -pthread

BUILD := build
BIN := $(BUILD)/mhf
SRC := src/main.cpp
HDRS := src/decimal.hpp src/bigint.hpp src/json_min.hpp src/cnum.hpp src/engine.hpp src/pipeline.hpp

.PHONY: all build clean test acceptance bench run-checks

all: build

build: $(BIN)

$(BIN): $(SRC) $(HDRS) Makefile
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) -o $@ $(SRC) $(LDFLAGS)

test: build
	python3 -m unittest discover -s tests -v

acceptance: build
	python3 acceptance.py

bench: build
	$(BIN) bench --rows 10000000 --shards 8 --repeats 7

run-checks: build
	bash scripts/run_checks.sh

clean:
	rm -rf $(BUILD)
