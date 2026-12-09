#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
"$ROOT_DIR/build.sh"
"$ROOT_DIR/build/test_segmented_scan"
