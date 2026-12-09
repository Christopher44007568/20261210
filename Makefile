CC      ?= cc
CFLAGS  ?= -O2 -std=c99 -Wall -Wextra -Werror
CPPFLAGS += -Iinclude
LDLIBS  += -lm

.PHONY: all test bench clean

all: build/test_seqtest build/bench_seqtest

build:
	mkdir -p build

build/seqtest.o: src/seqtest.c include/seqtest.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/test_seqtest: tests/test_seqtest.c build/seqtest.o include/seqtest.h
	$(CC) $(CPPFLAGS) $(CFLAGS) tests/test_seqtest.c build/seqtest.o -o $@ $(LDLIBS)

build/bench_seqtest: bench/bench_seqtest.c build/seqtest.o include/seqtest.h
	$(CC) $(CPPFLAGS) $(CFLAGS) bench/bench_seqtest.c build/seqtest.o -o $@ $(LDLIBS)

test: build/test_seqtest
	./build/test_seqtest

bench: build/bench_seqtest
	./build/bench_seqtest

clean:
	rm -rf build
