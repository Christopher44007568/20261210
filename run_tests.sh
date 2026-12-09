#!/usr/bin/env bash
# Runs the full test/benchmark suite using the user-local numpy install.
set -euo pipefail

cd "$(dirname "$0")"

export PYTHONPATH="$(pwd):${PYTHONPATH:-}"
export LD_LIBRARY_PATH="$HOME/pylibs/usr/lib/x86_64-linux-gnu/blas:$HOME/pylibs/usr/lib/x86_64-linux-gnu/lapack:$HOME/pylibs/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

python3 -m unittest discover -s tests -v
python3 bench/benchmark.py
