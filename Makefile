# multiscan — zero-dependency C11 multi-pattern scanner
CC ?= gcc
PYTHON ?= python3

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
BUILD := $(ROOT)/build

CFLAGS ?= -std=gnu11 -O3 -Wall -Wextra -Wno-unused-parameter
CFLAGS += -I$(ROOT)/include -pthread
LDFLAGS += -pthread

LIB := $(BUILD)/libmultiscan.so
CLI := $(BUILD)/multiscan
BENCH := $(BUILD)/bench_scan

.DEFAULT_GOAL := all
.PHONY: all lib cli bench-bin test bench memory clean

all: lib cli bench-bin

$(BUILD):
	mkdir -p $(BUILD)

lib: $(LIB)
cli: $(CLI)
bench-bin: $(BENCH)

$(LIB): $(ROOT)/src/multiscan.c $(ROOT)/include/multiscan.h | $(BUILD)
	$(CC) $(CFLAGS) -fPIC -shared -o $@ $(ROOT)/src/multiscan.c $(LDFLAGS)

$(CLI): $(ROOT)/src/multiscan_cli.c $(ROOT)/src/multiscan.c \
        $(ROOT)/include/multiscan.h | $(BUILD)
	$(CC) $(CFLAGS) -o $@ $(ROOT)/src/multiscan_cli.c $(ROOT)/src/multiscan.c \
	    $(LDFLAGS)

$(BENCH): $(ROOT)/src/bench_scan.c $(ROOT)/src/multiscan.c \
          $(ROOT)/include/multiscan.h | $(BUILD)
	$(CC) $(CFLAGS) -o $@ $(ROOT)/src/bench_scan.c $(ROOT)/src/multiscan.c \
	    -lm $(LDFLAGS)

test: all
	bash $(ROOT)/run_tests.sh

python-test: all
	PYTHONPATH=$(ROOT)/python $(PYTHON) -m unittest discover -s $(ROOT)/tests -v

memory: all
	PYTHONPATH=$(ROOT)/python $(PYTHON) $(ROOT)/bench/memory_check.py

bench: all
	PYTHONPATH=$(ROOT)/python $(PYTHON) $(ROOT)/bench/bench.py

clean:
	rm -rf $(BUILD)
	find $(ROOT)/python -type d -name __pycache__ -prune -exec rm -rf {} +
