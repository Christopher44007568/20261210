#!/usr/bin/env python3
"""Run the C throughput benchmark and enforce the 2 GB/s gate.

The C benchmark generates a deterministic large pattern set and corpus,
times the full public ms_scan() call (filter + verification + canonical
sort) and verifies the tail marker. The default ``binary`` profile exercises
the cache-friendly direct-table path with 120k two-byte signatures over a
256 MiB text buffer; the ``keyword`` profile (set MULTISCAN_BENCH_PROFILE)
exercises the Bloom-gated long-keyword path. The index-memory contract is
enforced separately by bench/memory_check.py.

Environment:
  MULTISCAN_BENCH_PROFILE binary|keyword|dense (default binary)
  MULTISCAN_BENCH_N      pattern count      (profile default)
  MULTISCAN_BENCH_MB     corpus MiB        (default 256)
  MULTISCAN_BENCH_ITERS  timed iterations   (default 3)
  MULTISCAN_MIN_GBPS     speed gate         (default 2.0)
  MULTISCAN_BENCH_QUICK=1 use a small fast workload (used by run_tests.sh)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH_BIN = os.path.join(ROOT, "build", "bench_scan")
RESULTS_DIR = os.path.join(ROOT, "bench", "results")


def main() -> int:
    if not os.path.exists(BENCH_BIN):
        subprocess.run(["make", "-C", ROOT, "bench-bin"], check=True)

    profile = os.environ.get("MULTISCAN_BENCH_PROFILE", "binary")
    quick = os.environ.get("MULTISCAN_BENCH_QUICK") == "1"
    default_n = {"binary": 120000, "keyword": 100000, "dense": 20000}[profile]
    n = os.environ.get("MULTISCAN_BENCH_N",
                       "20000" if quick else str(default_n))
    mb = os.environ.get("MULTISCAN_BENCH_MB", "64" if quick else "256")
    iters = os.environ.get("MULTISCAN_BENCH_ITERS", "3")
    min_gbps = os.environ.get("MULTISCAN_MIN_GBPS", "2.0")
    os.makedirs(RESULTS_DIR, exist_ok=True)
    out_json = os.path.join(RESULTS_DIR, "benchmark.json")

    cmd = [BENCH_BIN, "--profile", profile, "--n", n, "--mb", mb,
           "--iters", iters, "--min-gbps", min_gbps, "--json", out_json]
    print("+", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(proc.stdout)
    if proc.stderr.strip():
        sys.stderr.write(proc.stderr)

    if not os.path.exists(out_json):
        print("bench: no JSON result written", file=sys.stderr)
        return 1
    with open(out_json, "r", encoding="utf-8") as f:
        result = json.load(f)

    print(f"\n[bench] wrote {out_json}")
    print(f"[bench] profile={result.get('profile')} "
          f"median={result['median_gbps']:.3f} GB/s "
          f"best={result['best_gbps']:.3f} GB/s gate>={min_gbps} "
          f"speed_ok={result['speed_gate_ok']} "
          f"index_ratio={result['index_ratio']:.3f} "
          f"tail_ok={result['tail_marker_ok']}")

    if not result["speed_gate_ok"]:
        print(f"[bench] FAIL: median throughput {result['median_gbps']:.3f} "
              f"GB/s below {min_gbps}", file=sys.stderr)
        return 1
    if not result["tail_marker_ok"]:
        print("[bench] FAIL: tail marker missing", file=sys.stderr)
        return 1
    print("[bench] PASS: throughput and tail-coverage gates green "
          "(memory contract checked by memory_check.py)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
