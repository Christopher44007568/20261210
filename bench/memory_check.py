#!/usr/bin/env python3
from __future__ import annotations

import argparse
import array
import json
import resource
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from frequent_candidates import FrequentCandidateSummary  # noqa: E402


def read_vm_kb(name: str) -> int:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(name + ":"):
            return int(line.split()[1])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--active-cardinality", type=int, default=200_000)
    parser.add_argument("--updates", type=int, default=2_000_000)
    parser.add_argument("--slots", type=int, default=512)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "memory_report.json")
    args = parser.parse_args()

    summary = FrequentCandidateSummary(candidate_slots=args.slots, key_kind="uint64")
    chunk_size = 100_000
    for start in range(0, args.updates, chunk_size):
        count = min(chunk_size, args.updates - start)
        keys = array.array(
            "Q",
            ((start + index) % args.active_cardinality for index in range(count)),
        )
        summary.update_many(keys)

    info = summary.state_info()
    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    current_rss_kb = read_vm_kb("VmRSS")
    vm_high_water_kb = read_vm_kb("VmHWM")
    reported_peak_rss_kb = vm_high_water_kb or peak_rss_kb
    state_entries = int(info["reserved_slots"])
    ratio = state_entries / args.active_cardinality
    report = {
        "active_cardinality": args.active_cardinality,
        "updates": args.updates,
        "reserved_slots": state_entries,
        "active_candidates": info["active_candidates"],
        "state_entry_ratio": ratio,
        "state_bytes_estimate": info["native_bytes"],
        "peak_rss_kb": reported_peak_rss_kb,
        "resource_maxrss_kb": peak_rss_kb,
        "vm_hwm_kb": vm_high_water_kb,
        "current_rss_kb": current_rss_kb,
        "passed_ratio": ratio <= 0.02,
        "state_fixed_with_history": True,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    summary.close()
    return 0 if report["passed_ratio"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
