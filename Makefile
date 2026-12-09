GO ?= go

.PHONY: fmt vet test bench accept run-example clean

fmt:
	$(GO) fmt ./...

vet:
	$(GO) vet ./...

test:
	$(GO) test -count=1 ./...

bench:
	$(GO) test -run='^$$' -bench=. -benchtime=3s -count=1 .

accept:
	$(GO) run ./cmd/mysqlbench -accept -rows $(BENCH_ROWS) -block $(BENCH_BLOCK)

run-example:
	$(GO) run ./examples/quickstart

clean:
	rm -f mysqlbench cmd/mysqlbench/mysqlbench *.test cpu.prof mem.prof
