CC ?= gcc
CFLAGS ?= -O3 -march=native -Wall -Wextra -std=c11
CPPFLAGS += -Iinclude

LIB = src/setsketch.c

.PHONY: all test bench clean

all: build/test_setsketch build/bench

build:
	mkdir -p build

build/test_setsketch: tests/test_setsketch.c $(LIB) include/setsketch.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) tests/test_setsketch.c $(LIB) -lm -o $@

build/bench: bench/bench.c $(LIB) include/setsketch.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) bench/bench.c $(LIB) -lm -o $@

test: build/test_setsketch
	./build/test_setsketch

bench: build/bench
	./build/bench

clean:
	rm -rf build
