PY ?= python3

.PHONY: all native test acceptance bench check clean

all: native test acceptance bench

native:
	bash scripts/build_native.sh

test:
	$(PY) run_all_tests.py

acceptance:
	$(PY) -u acceptance.py

bench:
	$(PY) -m paircorr.benchmark --check

check: native test acceptance bench

clean:
	rm -f paircorr/native/libpaircorr.so
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf *.egg-info build dist
