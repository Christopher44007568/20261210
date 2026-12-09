CC ?= cc
CFLAGS ?= -std=gnu11 -O3 -march=native -Wall -Wextra -Wpedantic -fPIC
LDFLAGS ?=

LIB = ../src/mqtt5_publish/native/libmqtt5_fast.so

.PHONY: all clean bench

all: $(LIB) bench_mqtt5_native

$(LIB): mqtt5_publish.c mqtt5_publish.h
	@mkdir -p ../src/mqtt5_publish/native
	$(CC) $(CFLAGS) -shared $< -o $@ $(LDFLAGS)

bench_mqtt5_native: bench_mqtt5_native.c mqtt5_publish.c mqtt5_publish.h
	$(CC) $(CFLAGS) $< mqtt5_publish.c -o $@

bench: bench_mqtt5_native
	./bench_mqtt5_native

clean:
	rm -f bench_mqtt5_native $(LIB)
