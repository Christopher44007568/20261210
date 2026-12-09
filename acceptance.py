#!/usr/bin/env python3
"""Root-level entry point for the stochround acceptance gates.

Equivalent to ``python3 -m stochround.acceptance``::

    python3 acceptance.py            # full gates
    python3 acceptance.py --quick     # fast smoke profile
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stochround.acceptance import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
