#!/usr/bin/env python3
"""Command-line entry point for the packed-sequence throughput gate."""

from __future__ import annotations

import glob
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for candidate in glob.glob("/home/hj/.local/lib/python*/site-packages") + [
    str(Path.home() / ".local" / "lib" / "python3.12" / "site-packages")
]:
    if Path(candidate).is_dir() and candidate not in sys.path:
        sys.path.insert(0, candidate)

from packed_sequences.benchmark import main


if __name__ == "__main__":
    raise SystemExit(main())
