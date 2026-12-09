"""Throughput and resource-budget harness for the streaming parser.

The fixture is generated on disk first. Each timed parse runs in a fresh
subprocess so the measured peak RSS belongs to the parser process only.

Hard checks (both must hold):

* best-of-3 parse throughput >= ``MIN_THROUGHPUT_MB_S`` (80 MB/s);
* the parser's rolling-window high-water mark is <= 1.2x the largest object
  extent in the fixture (the parser never buffers a whole stream/document).

Peak RSS is reported for transparency; the streaming design keeps parser
working memory bounded by the read block plus one object prefix.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .fixture import write_large_fragment

MIN_THROUGHPUT_MB_S = 80.0
MAX_SINGLE_OBJECT_FACTOR = 1.2
MEASURE_RUNS = 3

_MEASURE_CODE = """
import json, os, sys, time
from pdf_fragments import parse_file
path = sys.argv[1]
block_size = int(sys.argv[2])
t0 = time.perf_counter()
report = parse_file(path, block_size=block_size)
elapsed = time.perf_counter() - t0
size = os.path.getsize(path)
vm_hwm_kb = 0
try:
    for line in open("/proc/self/status", encoding="ascii"):
        if line.startswith("VmHWM:"):
            vm_hwm_kb = int(line.split()[1])
            break
except OSError:
    import resource
    vm_hwm_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print(json.dumps({
    "seconds": elapsed,
    "bytes": size,
    "objects": len(report.objects),
    "edges": len(report.graph.edges),
    "max_window_bytes": report.stats["max_window_bytes"],
    "bytes_read": report.stats["bytes_read"],
    "max_rss_kb": vm_hwm_kb,
}))
"""


def _measure_subprocess(path: str, block_size: int) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root) + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-c", _MEASURE_CODE, path, str(block_size)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"benchmark parse subprocess failed ({completed.returncode}):\n"
            f"stdout={completed.stdout[-2000:]}\nstderr={completed.stderr[-4000:]}"
        )
    return json.loads(completed.stdout.strip().splitlines()[-1])


def run_benchmark(
    *,
    size_mb: float = 128.0,
    object_count: int = 4000,
    big_stream_mb: float = 16.0,
    block_size: int = 1 << 20,
    as_json: bool = False,
    keep_fixture: bool = False,
    fixture_path: str | None = None,
) -> dict[str, Any]:
    if fixture_path:
        path = fixture_path
        manifest = write_large_fragment(
            path,
            total_mb=size_mb,
            object_count=object_count,
            big_stream_mb=big_stream_mb,
        )
        cleanup = False
    else:
        handle = tempfile.NamedTemporaryFile(
            prefix="pdf-frag-bench-", suffix=".bin", delete=False
        )
        handle.close()
        path = handle.name
        manifest = write_large_fragment(
            path,
            total_mb=size_mb,
            object_count=object_count,
            big_stream_mb=big_stream_mb,
        )
        cleanup = not keep_fixture

    runs: list[dict[str, Any]] = []
    try:
        for _ in range(MEASURE_RUNS):
            runs.append(_measure_subprocess(path, block_size))
    finally:
        if cleanup:
            try:
                os.unlink(path)
            except OSError:
                pass

    speeds = [run["bytes"] / run["seconds"] / (1024 * 1024) for run in runs]
    best_index = min(range(len(runs)), key=lambda index: runs[index]["seconds"])
    best = runs[best_index]
    best_speed_mib_s = speeds[best_index]
    median_speed_mib_s = sorted(speeds)[len(speeds) // 2]

    largest = manifest["largest_object_extent"]
    window_high = max(run["max_window_bytes"] for run in runs)
    window_budget = int(MAX_SINGLE_OBJECT_FACTOR * largest)
    window_budget_passed = window_high <= window_budget
    speed_passed = best_speed_mib_s >= MIN_THROUGHPUT_MB_S
    rss_kb = best["max_rss_kb"]

    result = {
        "tool": "pdf_fragments.benchmark",
        "fixture": manifest,
        "runs": [
            {
                "seconds": round(run["seconds"], 4),
                "throughput_mib_s": round(speeds[index], 2),
                "objects": run["objects"],
                "edges": run["edges"],
                "max_window_bytes": run["max_window_bytes"],
                "max_rss_mib": round(run["max_rss_kb"] / 1024, 2),
            }
            for index, run in enumerate(runs)
        ],
        "best_throughput_mib_s": round(best_speed_mib_s, 2),
        "median_throughput_mib_s": round(median_speed_mib_s, 2),
        "min_throughput_floor_mb_s": MIN_THROUGHPUT_MB_S,
        "speed_passed": speed_passed,
        "largest_object_extent_bytes": largest,
        "largest_stream_length_bytes": manifest["largest_stream_length"],
        "window_high_water_bytes": window_high,
        "single_object_budget_bytes": window_budget,
        "max_single_object_factor": MAX_SINGLE_OBJECT_FACTOR,
        "resource_budget_passed": window_budget_passed,
        "peak_rss_mib": round(rss_kb / 1024, 2),
        "thresholds_passed": speed_passed and window_budget_passed,
    }

    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("PDF fragment parser benchmark")
        print(f"  fixture: {manifest['bytes'] / 1024 / 1024:.1f} MiB, "
              f"{manifest['object_count']} objects, "
              f"largest object {largest / 1024 / 1024:.2f} MiB")
        for index, run in enumerate(result["runs"]):
            print(f"  run {index + 1}: {run['seconds']:.3f}s "
                  f"{run['throughput_mib_s']:.1f} MiB/s "
                  f"rss {run['max_rss_mib']:.1f} MiB "
                  f"window {run['max_window_bytes'] / 1024:.0f} KiB")
        print(f"  best throughput: {result['best_throughput_mib_s']:.1f} MiB/s "
              f"(floor {MIN_THROUGHPUT_MB_S:.0f}) -> "
              f"{'PASS' if speed_passed else 'FAIL'}")
        print(f"  window high-water {window_high} B <= 1.2x largest object "
              f"({window_budget} B) -> {'PASS' if window_budget_passed else 'FAIL'}")
        print(f"  peak RSS (parser subprocess): {result['peak_rss_mib']} MiB")
        print(f"  OVERALL: {'PASS' if result['thresholds_passed'] else 'FAIL'}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size-mb", type=float, default=128.0)
    parser.add_argument("--object-count", type=int, default=4000)
    parser.add_argument("--big-stream-mb", type=float, default=16.0)
    parser.add_argument("--block-size", type=int, default=1 << 20)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--keep-fixture", action="store_true")
    parser.add_argument("--fixture-path", default=None)
    args = parser.parse_args(argv)
    result = run_benchmark(
        size_mb=args.size_mb,
        object_count=args.object_count,
        big_stream_mb=args.big_stream_mb,
        block_size=args.block_size,
        as_json=args.json,
        keep_fixture=args.keep_fixture,
        fixture_path=args.fixture_path,
    )
    return 0 if result["thresholds_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
