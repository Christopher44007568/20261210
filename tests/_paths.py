"""Shared sys.path setup for the multiscan test suite."""
import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
PYTHON_DIR = os.path.join(ROOT, "python")
BUILD_DIR = os.path.join(ROOT, "build")
CLI_BIN = os.path.join(BUILD_DIR, "multiscan")
BENCH_BIN = os.path.join(BUILD_DIR, "bench_scan")
LIB_SO = os.path.join(BUILD_DIR, "libmultiscan.so")

for _p in (PYTHON_DIR, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)
