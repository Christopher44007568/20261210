#!/usr/bin/env bash
# Build the optional C acceleration kernel.  Uses $STOCHROUND_CC if set,
# otherwise zig from the ziglang wheel, otherwise a system cc/gcc/clang.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m stochround.cli build-native --verbose
