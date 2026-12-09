PYTHON ?= python3
NATIVE_LIB := elias_fano/libefano.so

.PHONY: native extension test bench acceptance check clean

native: $(NATIVE_LIB)

$(NATIVE_LIB): elias_fano/_ef_core.c
	$(CC) -O3 -march=native -std=c11 -shared -fPIC \
		$< -o $@

test: native
	$(PYTHON) -m unittest discover -s tests -v

bench: native
	$(PYTHON) benchmarks/benchmark.py

acceptance: native
	$(PYTHON) acceptance.py

check: native acceptance

clean:
	rm -f $(NATIVE_LIB)
