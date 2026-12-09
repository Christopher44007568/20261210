CXX ?= g++
CXXFLAGS ?= -std=c++17 -O3 -DNDEBUG -Wall -Wextra -Wpedantic -Wshadow -Iinclude
SANITIZE ?=
ifeq ($(SANITIZE),1)
CXXFLAGS += -g -O1 -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined
endif

LIB_SOURCES := src/wasm_validator.cpp src/sections.cpp src/function_body.cpp
LIB_OBJECTS := $(LIB_SOURCES:src/%.cpp=build/%.o)

.PHONY: all clean test sanitize bench

all: build/wasmflow-validate build/test_validator build/wasmflow-bench

build:
	mkdir -p build artifacts

build/%.o: src/%.cpp | build
	$(CXX) $(CXXFLAGS) -c $< -o $@

build/wasmflow-validate: src/main.cpp $(LIB_OBJECTS) | build
	$(CXX) $(CXXFLAGS) src/main.cpp $(LIB_OBJECTS) $(LDFLAGS) -o $@

build/test_validator: tests/test_validator.cpp $(LIB_OBJECTS) | build
	$(CXX) $(CXXFLAGS) tests/test_validator.cpp $(LIB_OBJECTS) $(LDFLAGS) -o $@

build/wasmflow-bench: tools/bench.cpp $(LIB_OBJECTS) | build
	$(CXX) $(CXXFLAGS) tools/bench.cpp $(LIB_OBJECTS) $(LDFLAGS) -o $@

test: build/test_validator
	./build/test_validator

sanitize:
	$(MAKE) clean
	$(MAKE) test SANITIZE=1

bench: build/wasmflow-bench
	./build/wasmflow-bench --functions 21000 --instr 1024 --chunk 65536 --runs 5 \
		--report artifacts/benchmark-report.json

clean:
	rm -rf build
