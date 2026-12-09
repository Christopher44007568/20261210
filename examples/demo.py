#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from frequent_candidates import FrequentCandidateSummary


def main() -> None:
    first = FrequentCandidateSummary(candidate_slots=32)
    first.update_many([
        "request-001", "request-001", "request-001",
        "request-002", "request-002",
        "rare-0001", "rare-0002",
    ])

    second = FrequentCandidateSummary(candidate_slots=32)
    second.update_many(["request-001"] * 7 + ["request-003"] * 4)

    merged = FrequentCandidateSummary.merge_shards([first, second], candidate_slots=32)
    print("merged candidates:")
    for candidate in merged.candidates():
        print(f"  {candidate.key!r}: mg_count={candidate.count} "
              f"bound={candidate.error_bound} upper={candidate.upper_count}")

    merged.reset()
    print("after reset:", merged.total_updates, merged.candidates())


if __name__ == "__main__":
    main()
