"""Pytest configuration: ensure the repository root is importable.

The test file also inserts the root itself, so this only matters for pytest
collection of tests from ``tests/`` without an installed package.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
