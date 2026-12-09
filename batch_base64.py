#!/usr/bin/env python3
"""Repository-root Python batch entry for the Rust Base64 component."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "python"))

from base64_batch.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
