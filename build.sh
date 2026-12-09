#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
make -j"$(nproc 2>/dev/null || echo 4)" CXX="${CXX:-g++}" all
