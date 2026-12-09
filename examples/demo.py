#!/usr/bin/env python3
from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ksdiff import KSDiffer, ks_diff


def main() -> int:
    a = [0.1, 0.2, 0.2, 0.4, None, float("nan"), 0.7]
    b = [0.2, 0.2, 0.3, 0.5, 0.6, "NA"]
    one_shot = ks_diff(a, b, parse_numeric_strings=True, p_value=True)
    print("one-shot:", one_shot.to_dict())

    rng = random.Random(20261210)
    large_a = [rng.random() for _ in range(200_000)]
    large_b = [min(1.0, rng.random() + 0.03) for _ in range(220_000)]

    differ = KSDiffer(p_value=False)
    for start in range(0, len(large_a), 17_321):
        differ.add_a(large_a[start : start + 17_321])
    for start in range(0, len(large_b), 19_777):
        differ.add_b(large_b[start : start + 19_777])
    chunked = differ.result()
    reference = ks_diff(large_a, large_b, p_value=False)

    print("chunked:", chunked.statistic, chunked.location, chunked.backend)
    print("full   :", reference.statistic, reference.location, reference.backend)
    assert chunked.statistic == reference.statistic
    assert chunked.location == reference.location
    print("demo OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
