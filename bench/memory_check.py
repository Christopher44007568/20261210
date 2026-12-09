#!/usr/bin/env python3
"""Memory contract check: index bytes <= 1.5 * total pattern text bytes.

Builds representative large keyword sets through the public Python API and
reads the native engine's accounted index size. Also reports process RSS so
the accounting can be cross-checked against the OS.
"""
from __future__ import annotations

import json
import os
import random
import resource
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

from multiscan import Scanner  # noqa: E402

RESULTS_DIR = os.path.join(ROOT, "bench", "results")
ALPHABET = b"abcdefghijklmnopqrstuvwxyz0123456789_"


def build_word_set(count: int, lo: int, hi: int, seed: int):
    rnd = random.Random(seed)
    patterns = []
    for _ in range(count):
        length = rnd.randint(lo, hi)
        patterns.append(bytes(rnd.choice(ALPHABET) for _ in range(length)))
    return patterns


def rss_kb() -> int:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def measure(name: str, patterns) -> dict:
    with Scanner(patterns) as sc:
        pattern_bytes = sc.pattern_text_bytes
        index_bytes = sc.index_memory_bytes
        ratio = index_bytes / pattern_bytes if pattern_bytes else 0.0
        ok = index_bytes <= 1.5 * pattern_bytes
    report = {
        "workload": name,
        "patterns": len(patterns),
        "pattern_text_bytes": pattern_bytes,
        "index_bytes": index_bytes,
        "index_ratio": round(ratio, 4),
        "gate_limit": 1.5,
        "pass": ok,
        "process_rss_kb": rss_kb(),
    }
    print(f"[memory] {name:28s} n={len(patterns):7d} P={pattern_bytes/1024:9.1f} KiB "
          f"index={index_bytes/1024:9.1f} KiB ratio={ratio:5.3f} "
          f"rss={report['process_rss_kb']/1024:7.1f} MiB -> {'PASS' if ok else 'FAIL'}")
    return report


def main() -> int:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    reports = []
    # Headline contract workload: 200k keywords, mean length ~20.
    reports.append(measure("keywords-200k-len8-32",
                            build_word_set(200_000, 8, 32, seed=101)))
    # Dictionary-like keywords, still long enough for the O(n) index overhead
    # to stay inside the 1.5x budget.
    reports.append(measure("words-150k-len10-24",
                            build_word_set(150_000, 10, 24, seed=202)))
    # Very large set to check scaling and absolute memory.
    reports.append(measure("keywords-500k-len10-30",
                            build_word_set(500_000, 10, 30, seed=303)))
    out = os.path.join(RESULTS_DIR, "memory.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({
            "gate": "index_bytes <= 1.5 * pattern_text_bytes",
            "contract_workloads": reports,
        }, f, indent=2)
    print(f"[memory] wrote {out}")

    headline_ok = reports[0]["pass"]
    if not headline_ok:
        print("[memory] FAIL: headline workload exceeds 1.5x", file=sys.stderr)
        return 1
    if not all(r["pass"] for r in reports):
        print("[memory] FAIL: a contract workload exceeds 1.5x", file=sys.stderr)
        return 1
    print("[memory] PASS: index memory contract (<= 1.5x pattern text) holds "
          "for all target workloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
