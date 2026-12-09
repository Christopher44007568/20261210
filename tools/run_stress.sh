#!/usr/bin/env bash
# Extra adversarial differential sweep (400+ random parameter/data cases plus
# empty batch) against the in-repo double reference. Requires ./build.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
[[ -f build/libconv2d.a ]] || ./build.sh
g++ -O3 -std=c++17 -pthread -Iinclude -Isrc \
    tests/stress_extra.cpp build/libconv2d.a -o build/conv2d_stress
./build/conv2d_stress
