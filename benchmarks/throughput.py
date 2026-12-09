#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE_SITE_PACKAGES = Path("/home/hj/.local/lib/python3.12/site-packages")
for path in (ROOT, CANDIDATE_SITE_PACKAGES):
    if path.is_dir() and str(path) not in sys.path:
        sys.path.insert(0, str(path))

from multitask_trainer.benchmark import main


if __name__ == "__main__":
    raise SystemExit(main())
