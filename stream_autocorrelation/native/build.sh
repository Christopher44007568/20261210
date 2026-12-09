#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CC_BIN="${SAC_CC:-cc}"
"$CC_BIN" -std=c11 -O3 -fPIC -shared -Wall -Wextra \
  "$DIR/sac_kernel.c" -o "$DIR/libsackernel.so" -lm
echo "built $DIR/libsackernel.so"
