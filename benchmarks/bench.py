#!/usr/bin/env python3
"""Convenience wrapper around :mod:`paircorr.benchmark`.

Usage:
    python3 benchmarks/bench.py --check
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from paircorr.benchmark import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
