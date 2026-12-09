#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
BENCH = ROOT / "build" / "bench_mask_attention"

SPEEDUP_GATE = 3.0
MEMORY_RATIO_GATE = 0.60


def run_benchmark(mode: str, threads: int, json_name: str, log_name: str) -> dict:
    json_path = ARTIFACTS / json_name
    log_path = ARTIFACTS / log_name
    command = [
        str(BENCH),
        "--mode",
        mode,
        "--batch",
        "4",
        "--heads",
        "8",
        "--query",
        "256",
        "--key",
        "2048",
        "--dim",
        "64",
        "--block",
        "64",
        "--warmup",
        "3",
        "--runs",
        "11",
        "--threads",
        str(threads),
        "--json",
        str(json_path),
    ]

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=300,
            check=False,
        )

    if completed.returncode != 0 or not json_path.exists():
        print(f"benchmark {mode} failed; see {log_path}", file=sys.stderr)
        if log_path.exists():
            print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
        raise SystemExit(1)

    return json.loads(json_path.read_text(encoding="utf-8"))


def main() -> int:
    if not BENCH.exists():
        print("missing build/bench_mask_attention; run make first", file=sys.stderr)
        return 2

    threads = int(os.environ.get("MASKATTN_BENCH_THREADS", str(os.cpu_count() or 1)))
    tiled_data = run_benchmark("tiled", threads, "bench-tiled.json", "bench-tiled.log")
    full_data = run_benchmark("full", 1, "bench-full.json", "bench-full.log")

    tiled = tiled_data["reports"][0]
    full = full_data["reports"][0]
    if not tiled.get("ok") or not full.get("ok"):
        print("benchmark reported unsuccessful run", file=sys.stderr)
        return 1

    speedup = full["median_seconds"] / tiled["median_seconds"]
    memory_ratio = tiled["counted_peak_bytes"] / full["counted_peak_bytes"]
    rss_ratio = tiled["max_rss_kib"] / max(1, full["max_rss_kib"])

    checks = {
        "speedup_at_least_3x": speedup >= SPEEDUP_GATE,
        "logical_peak_below_60_percent": memory_ratio < MEMORY_RATIO_GATE,
        "rss_peak_below_60_percent_observed": rss_ratio < MEMORY_RATIO_GATE,
    }
    ok = all(checks.values())

    combined = {
        "ok": ok,
        "gates": {
            "speedup_gate": SPEEDUP_GATE,
            "memory_ratio_gate": MEMORY_RATIO_GATE,
        },
        "configuration": {
            "batch": 4,
            "heads": 8,
            "query_max": 256,
            "key_max": 2048,
            "head_dim": 64,
            "key_block": 64,
            "tiled_threads": threads,
            "full_threads": 1,
            "runs": 11,
            "warmup": 3,
        },
        "metrics": {
            "tiled_median_seconds": tiled["median_seconds"],
            "full_median_seconds": full["median_seconds"],
            "speedup": speedup,
            "tiled_counted_peak_bytes": tiled["counted_peak_bytes"],
            "full_counted_peak_bytes": full["counted_peak_bytes"],
            "memory_peak_ratio": memory_ratio,
            "tiled_max_rss_kib": tiled["max_rss_kib"],
            "full_max_rss_kib": full["max_rss_kib"],
            "rss_ratio": rss_ratio,
            "tiled_qk_gflops": tiled["qk_gflops"],
            "full_qk_gflops": full["qk_gflops"],
        },
        "checks": checks,
        "reports": {"tiled": tiled_data, "full": full_data},
    }

    (ARTIFACTS / "benchmark.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (ARTIFACTS / "acceptance.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(
        f"speedup={speedup:.3f}x "
        f"memory_ratio={memory_ratio:.4f} "
        f"rss_ratio={rss_ratio:.4f} "
        f"tiled={tiled['median_seconds'] * 1000:.1f}ms "
        f"full={full['median_seconds'] * 1000:.1f}ms "
        f"threads={threads}"
    )
    for name, passed in checks.items():
        print(f"  {'PASS' if passed else 'FAIL'} {name}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
