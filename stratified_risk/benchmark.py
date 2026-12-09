"""吞吐与资源基准。

闸门口径与题面一致：一次 ``update`` 处理至少 500 万条记录，以
``记录数 / update 耗时`` 计每秒条数；为平滑共享机器上的瞬时调度抖动，
闸门对同一 500 万条批次在多个全新累加器上重复 ``gate_repeats`` 次，
取中位速率与 5,000,000 比较。

诊断项还包括：100 万条小批的逐次速率、同一累加器持续多批速率、
高基数 ``(layer, category)`` 组合下的速率与状态字节、个体三元组路径，
以及进程最大 RSS。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import resource
import sys
import time
from pathlib import Path
from statistics import median

from .accumulator import StratifiedRisk


def _rss_kib() -> int:
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def _gen_agg_batch(size: int, rng: random.Random, n_layers: int,
                   n_categories: int) -> list[tuple]:
    layers = [f"L{i:05d}" for i in range(n_layers)]
    categories = [f"C{j}" for j in range(n_categories)]
    rows: list[tuple] = []
    append = rows.append
    for _ in range(size):
        layer = layers[rng.randrange(n_layers)]
        category = categories[rng.randrange(n_categories)]
        exposure = rng.randint(1, 500)
        events = rng.randint(0, exposure)
        append((layer, category, events, exposure))
    return rows


def _gen_binary_batch(size: int, rng: random.Random, n_layers: int,
                     n_categories: int) -> list[tuple]:
    layers = [f"L{i:05d}" for i in range(n_layers)]
    categories = [f"C{j}" for j in range(n_categories)]
    rows: list[tuple] = []
    append = rows.append
    for _ in range(size):
        append((
            layers[rng.randrange(n_layers)],
            categories[rng.randrange(n_categories)],
            rng.randrange(2),
        ))
    return rows


def _time_update(tool: StratifiedRisk, batch: list[tuple]) -> float:
    start = time.perf_counter()
    tool.update(batch)
    return time.perf_counter() - start


def run_benchmark(total_records: int = 5_000_000, batch_size: int = 1_000_000,
                  required_rate: float = 5_000_000.0, seed: int = 20261210,
                  gate_repeats: int = 3) -> dict:
    # 预热（小批次，触发分支与缓存稳定）。
    warm = _gen_agg_batch(20_000, random.Random(seed + 1), 64, 4)
    warm_tool = StratifiedRisk()
    _time_update(warm_tool, warm)
    del warm, warm_tool

    # 1) 闸门：单次 update 处理 total_records 条的大批次，重复取中位。
    gate_batch = _gen_agg_batch(
        total_records, random.Random(seed + 3), n_layers=256, n_categories=8
    )
    gate_rates: list[float] = []
    gate_seconds: list[float] = []
    gate_cells = 0
    for _ in range(gate_repeats):
        tool = StratifiedRisk()
        seconds = _time_update(tool, gate_batch)
        gate_seconds.append(seconds)
        gate_rates.append(total_records / seconds)
        gate_cells = tool.cell_count
        del tool
    gate_median = median(gate_rates)
    gate_min = min(gate_rates)
    throughput_passed = gate_median >= required_rate
    del gate_batch

    # 2) 诊断：100 万条小批逐次更新（全新累加器）。
    rng = random.Random(seed)
    n_batches = max(1, total_records // batch_size)
    actual_total = n_batches * batch_size
    per_call_rates: list[float] = []
    per_call_seconds: list[float] = []
    for _ in range(n_batches):
        batch = _gen_agg_batch(batch_size, rng, n_layers=256, n_categories=8)
        tool = StratifiedRisk()
        seconds = _time_update(tool, batch)
        per_call_seconds.append(seconds)
        per_call_rates.append(batch_size / seconds)
        del tool, batch
    median_rate = median(per_call_rates)
    min_rate = min(per_call_rates)

    # 3) 同一累加器持续喂入多批。
    sustained_tool = StratifiedRisk()
    sustained_seconds = 0.0
    sustained_records = 0
    rng2 = random.Random(seed + 7)
    for _ in range(n_batches):
        batch = _gen_agg_batch(batch_size, rng2, n_layers=256, n_categories=8)
        sustained_seconds += _time_update(sustained_tool, batch)
        sustained_records += len(batch)
        del batch
    sustained_rate = sustained_records / sustained_seconds
    sustained_state_bytes = sustained_tool.state_bytes()
    sustained_cells = sustained_tool.cell_count
    del sustained_tool

    # 4) 高基数组合：20,000 层 × 2 类 = 40,000 个实际组合。
    hc_batches = 2
    hc_rates: list[float] = []
    hc_tool = StratifiedRisk()
    hc_seconds = 0.0
    hc_rng = random.Random(seed + 13)
    for _ in range(hc_batches):
        batch = _gen_agg_batch(batch_size, hc_rng, n_layers=20_000, n_categories=2)
        seconds = _time_update(hc_tool, batch)
        hc_seconds += seconds
        hc_rates.append(batch_size / seconds)
        del batch
    hc_rate = (hc_batches * batch_size) / hc_seconds
    hc_cells = hc_tool.cell_count
    hc_state_bytes = hc_tool.state_bytes()
    del hc_tool

    # 5) 个体二进制行热路径。
    bin_rates: list[float] = []
    bin_rng = random.Random(seed + 29)
    for _ in range(2):
        batch = _gen_binary_batch(batch_size, bin_rng, n_layers=256, n_categories=4)
        tool = StratifiedRisk()
        seconds = _time_update(tool, batch)
        bin_rates.append(batch_size / seconds)
        del tool, batch
    binary_median = median(bin_rates)

    rss_kib = _rss_kib()
    report = {
        "component": "stratified-risk",
        "version": "1.0.0",
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
        },
        "gate": {
            "required_rate_per_second": required_rate,
            "metric": (
                f"median of {gate_repeats} single-update runs, "
                f"each batch={total_records} records (256 layers x 8 categories)"
            ),
            "throughput_passed": throughput_passed,
        },
        "gate_runs": {
            "records_per_update": total_records,
            "repeats": gate_repeats,
            "rates_per_second": [round(r, 1) for r in gate_rates],
            "seconds": [round(s, 6) for s in gate_seconds],
            "median_update_rate_per_second": round(gate_median, 1),
            "min_update_rate_per_second": round(gate_min, 1),
            "cells": gate_cells,
        },
        "primary_agg": {
            "records": actual_total,
            "batches": n_batches,
            "batch_size": batch_size,
            "layers": 256,
            "categories": 8,
            "combos": 256 * 8,
            "per_update_rates_per_second": [round(r, 1) for r in per_call_rates],
            "per_update_seconds": [round(s, 6) for s in per_call_seconds],
            "median_update_rate_per_second": round(median_rate, 1),
            "min_update_rate_per_second": round(min_rate, 1),
        },
        "sustained_same_analyzer": {
            "records": sustained_records,
            "seconds": round(sustained_seconds, 6),
            "rate_per_second": round(sustained_rate, 1),
            "cells": sustained_cells,
            "state_bytes_estimate": sustained_state_bytes,
            "bytes_per_cell_estimate": round(sustained_state_bytes / max(1, sustained_cells), 1),
        },
        "high_cardinality": {
            "records": hc_batches * batch_size,
            "layers": 20_000,
            "categories": 2,
            "expected_combos": 40_000,
            "actual_cells": hc_cells,
            "sparse_exact": hc_cells == 40_000,
            "per_update_rates_per_second": [round(r, 1) for r in hc_rates],
            "aggregate_rate_per_second": round(hc_rate, 1),
            "state_bytes_estimate": hc_state_bytes,
            "bytes_per_cell_estimate": round(hc_state_bytes / max(1, hc_cells), 1),
        },
        "binary_rows": {
            "records": 2 * batch_size,
            "median_update_rate_per_second": round(binary_median, 1),
        },
        "process_max_rss_kib": rss_kib,
        "gates": {
            "throughput_passed": throughput_passed,
            "high_cardinality_sparse_passed": hc_cells == 40_000,
        },
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="stratified_risk 吞吐/资源基准")
    parser.add_argument("--records", type=int, default=5_000_000,
                        help="闸门单次 update 的记录数（默认 5,000,000）")
    parser.add_argument("--batch-size", type=int, default=1_000_000,
                        help="1M 诊断分批大小")
    parser.add_argument("--gate-repeats", type=int, default=3)
    parser.add_argument("--require-throughput", type=float, default=5_000_000)
    parser.add_argument("--output", default="artifacts/benchmark-report.json")
    args = parser.parse_args(argv)

    report = run_benchmark(
        total_records=args.records,
        batch_size=args.batch_size,
        required_rate=args.require_throughput,
        gate_repeats=args.gate_repeats,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text + "\n", encoding="utf-8")
    print(f"\nbenchmark report -> {output}", file=sys.stderr)
    print(
        f"gate median per-update rate = "
        f"{report['gate_runs']['median_update_rate_per_second']:,.0f} rec/s "
        f"(min {report['gate_runs']['min_update_rate_per_second']:,.0f}; "
        f"gate {args.require_throughput:,.0f}) -> "
        f"{'PASS' if report['gates']['throughput_passed'] else 'FAIL'}",
        file=sys.stderr,
    )
    return 0 if report["gates"]["throughput_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
