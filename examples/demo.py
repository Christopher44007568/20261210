#!/usr/bin/env python3
"""Small deterministic demo for the permutation_tester package."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from permutation_tester import permutation_test

DATA = {
    "control": [1, 1, 2, 3, 3, 5, 7, 7, 9],
    "treatment": [2, 4, 4, 6, 8, 8, 9, 12, 13, 15],
}


def main() -> None:
    result = permutation_test(
        groups=DATA,
        alternative="two-sided",
        n_permutations=2000,
        seed=20261210,
        workers=1,
        shard_count=4,
        keep_distribution=True,
    )
    print(result.to_json(indent=2))
    print(f"fingerprint={result.fingerprint()}")

    early = permutation_test(
        groups=DATA,
        alternative="two-sided",
        n_permutations=2000,
        seed=20261210,
        workers=4,
        shard_size=100,
        early_stop={
            "mode": "precision",
            "min_permutations": 100,
            "target_half_width": 0.15,
        },
    )
    print(
        json.dumps(
            {
                "early_completed": early.evaluated_permutations,
                "early_stopped": early.early_stopped,
                "stop_reason": early.stop_reason,
                "p_value": early.p_value,
                "fingerprint": early.fingerprint(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
