#!/usr/bin/env python3
"""Generate the small checked-in example batch and its exact reference result.

Run from the repository root:
    python3 examples/make_example.py

The example is split across three shards that intentionally overlap (a
duplicated hypothesis), and includes tiny p-values, an exact boundary tie,
missing markers, NaN and an unparsable token.  ``examples/expected.json`` is
produced by the stdlib Fraction oracle (mhf_reference.py); the C++ CLI must
reproduce it exactly.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import mhf_reference as ref  # noqa: E402

Q = "0.05"

# Each shard is a list of (id, raw p token).  SHARD_A and SHARD_B both carry
# H002 with the same p (cross-shard duplicate) to show dedup.
SHARD_A = [
    ("H001", "1e-250"),          # extremely small, exact decimal order
    ("H002", "0.001"),           # duplicated in shard B
    ("H003", "0.010"),           # equivalent decimal to 0.01
    ("H004", "0.02"),
    ("H005", "0.03"),
    ("H006", "0.04"),
    ("H007", "0.05"),
    ("H008", "0.5"),
    ("M001", "NA"),              # missing marker -> quarantine
    ("M002", ""),                # empty missing -> quarantine
]
SHARD_B = [
    ("H002", "0.001"),           # cross-shard duplicate delivery
    ("H009", "0.0005"),
    ("H010", "0.015"),
    ("H011", "0.025"),           # boundary-adjacent
    ("H012", "0.025000000000000001"),  # 1e-18 above the decimal boundary
    ("H013", "0.9"),
    ("M003", "NaN"),             # non-finite -> quarantine
    ("M004", "null"),            # missing marker -> quarantine
    ("X001", "not-a-p"),         # unparsable -> quarantine
]
SHARD_C = [
    ("H014", "5e-324"),          # smallest positive decimal in the set
    ("H015", "0.0001"),
    ("H016", "0.020"),
    ("H017", "0.030"),
    ("H018", "1.0"),
    ("M005", "1.5"),             # out of range -> quarantine
    ("M006", "-0.1"),            # out of range -> quarantine
]


def main() -> int:
    shards_dir = Path(__file__).parent / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, rows in [("shard_a.csv", SHARD_A), ("shard_b.csv", SHARD_B),
                       ("shard_c.csv", SHARD_C)]:
        p = shards_dir / name
        p.write_text("id,p\n" + "".join(f"{pid},{raw}\n" for pid, raw in rows),
                     encoding="utf-8")
        paths.append(p)

    oracle = ref.load_batch(paths, Q)
    expected = {
        "q": Q,
        "input_rows": oracle["input_rows"],
        "m": oracle["m"],
        "k": oracle["k"],
        "discoveries": oracle["discoveries"],
        "boundary_p": str(oracle["boundary"]["p"]) if oracle["boundary"] else None,
        "boundary_critical": str(oracle["boundary"]["critical"]) if oracle["boundary"] else None,
        "duplicate_rows_removed": oracle["duplicate_rows"],
        "quarantine": [
            {"shard": q["shard"], "line": q["line"], "id": q["id"],
             "raw": q["raw"], "reason": q["reason"]}
            for q in oracle["quarantine"]
        ],
        "ranks": {pid: oracle["rank_of"][pid] for pid in sorted(oracle["rank_of"])},
    }
    out = Path(__file__).parent / "expected.json"
    out.write_text(json.dumps(expected, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print(f"wrote {paths[0].parent}/*.csv and {out}")
    print(f"m={expected['m']} k={expected['k']} discoveries={expected['discoveries']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
