.PHONY: native test acceptance bench clean

native:
	bash stream_autocorrelation/native/build.sh

test:
	python3 -m unittest discover -s tests -p 'test_*.py' -v

acceptance:
	python3 -m stream_autocorrelation.acceptance

bench:
	python3 -m stream_autocorrelation.benchmark --require-throughput 200000 \
	  --output artifacts/benchmark-report.json

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -f stream_autocorrelation/native/libsackernel.so
