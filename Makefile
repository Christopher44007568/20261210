.PHONY: test acceptance bench all example clean

PY ?= python3

test:
	$(PY) -m unittest discover -s tests -p 'test_*.py' -v

acceptance:
	$(PY) acceptance.py

bench:
	$(PY) -m stratified_risk.benchmark --records 5000000 --batch-size 1000000 \
	  --require-throughput 5000000 --output artifacts/benchmark-report.json

all: test bench acceptance

example:
	$(PY) examples/quickstart.py

scenario:
	$(PY) examples/evaluation_scenario.py

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
