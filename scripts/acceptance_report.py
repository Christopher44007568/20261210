#!/usr/bin/env python3
"""Summarize benchmark/matrix JSON into artifacts/acceptance-report.json."""

import argparse
import json
import platform
from datetime import datetime, timezone
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", required=True)
    ap.add_argument("--matrix", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    bench = json.loads(Path(args.bench).read_text())
    matrix = json.loads(Path(args.matrix).read_text())

    p99_ns = bench["latency_ns"]["p99"]
    resource_ratio = bench["resource"]["peak_ratio"]
    gates = {
        "p99_under_200us": bool(bench["p99_pass"]) and p99_ns < 200_000,
        "resource_under_2_5x": bool(bench["resource"]["pass"])
        and resource_ratio <= 2.5,
        "scan_order_and_verify": bool(bench["scan"]["order_and_verify_ok"]),
        "capacity_matrix_p99_all": all(c["p99_pass"] for c in matrix),
        "capacity_matrix_resource_c4_8_16": all(
            c["resource"]["pass"] for c in matrix if c["capacity"] >= 4
        ),
    }

    report = {
        "tool": "paged-index acceptance",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "machine": platform.machine(),
        },
        "gate_config": {
            "capacity": bench["capacity"],
            "requests": bench["requests"],
            "build_entries": bench["build_entries"],
        },
        "headline": {
            "p99_ns": p99_ns,
            "p99_us": round(p99_ns / 1000.0, 3),
            "p99_limit_us": 200.0,
            "p50_ns": bench["latency_ns"]["p50"],
            "p95_ns": bench["latency_ns"]["p95"],
            "max_ns": bench["latency_ns"]["max"],
            "peak_resource_ratio": round(resource_ratio, 4),
            "resource_limit": 2.5,
            "peak_index_bytes": bench["resource"]["peak_index_bytes"],
            "peak_net_bytes": bench["resource"]["peak_net_bytes"],
            "scan_entries": bench["scan"]["entries"],
            "scan_latency_us": bench["scan"]["latency_us"],
            "scan_throughput_meps": bench["scan"]["throughput_meps"],
        },
        "capacity_matrix": [
            {
                "capacity": c["capacity"],
                "p99_us": round(c["latency_ns"]["p99"] / 1000.0, 3),
                "p99_pass": c["p99_pass"],
                "peak_resource_ratio": round(c["resource"]["peak_ratio"], 3),
                "resource_pass": c["resource"]["pass"],
                "scan_order_and_verify_ok": c["scan"]["order_and_verify_ok"],
            }
            for c in matrix
        ],
        "gates": gates,
        "passed": all(gates.values()),
    }

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"passed": report["passed"], "gates": gates,
                      "headline": report["headline"]}, indent=2,
                     ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
