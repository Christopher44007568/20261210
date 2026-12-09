#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CC_BIN="${CC:-cc}"
CFLAGS="${CFLAGS:--std=gnu11 -O3 -march=native -Wall -Wextra -Wpedantic -fPIC}"

mkdir -p "$ROOT/src/mqtt5_publish/native"
$CC_BIN $CFLAGS -shared "$ROOT/native/mqtt5_publish.c" \
  -o "$ROOT/src/mqtt5_publish/native/libmqtt5_fast.so"
$CC_BIN $CFLAGS "$ROOT/native/bench_mqtt5_native.c" "$ROOT/native/mqtt5_publish.c" \
  -o "$ROOT/native/bench_mqtt5_native"

echo "Built native MQTT5 core: $ROOT/src/mqtt5_publish/native/libmqtt5_fast.so"
