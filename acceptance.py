#!/usr/bin/env python3
"""Root compatibility entry point for scripts/acceptance.py."""

from pathlib import Path
import runpy

SCRIPT = Path(__file__).resolve().parent / "scripts" / "acceptance.py"
runpy.run_path(str(SCRIPT), run_name="__main__")
