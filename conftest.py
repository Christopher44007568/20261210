"""Pytest compatibility shim: make the repository root importable.

The project's primary test entry points are ``run_all_tests.py`` and
``python3 -m unittest discover -s tests``; this file additionally ensures
``import paircorr`` works when the suite is collected by pytest from the
repository root.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
