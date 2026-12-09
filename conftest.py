"""Pytest compatibility shim: make the repository root importable.

The primary entries are ``python3 run_all_tests.py`` and
``python3 -m unittest discover -s tests``; this file also lets plain
``pytest`` collect the suite from the repository root.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
