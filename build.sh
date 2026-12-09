#!/usr/bin/env bash
# Build the multiscan shared library, CLI and benchmark with the system C
# compiler. Zero third-party dependencies.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
make -C "$ROOT" all "$@"
