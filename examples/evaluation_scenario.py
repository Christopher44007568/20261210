#!/usr/bin/env python3
"""题面评估场景的可运行演示：按层拆散 -> 乱序送入 -> 与整表一次计算比对。

运行：``python3 examples/evaluation_scenario.py``
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stratified_risk import StratifiedRisk  # noqa: E402


def build_demo_table(seed: int = 7, n_layers: int = 40) -> list[tuple]:
    rng = random.Random(seed)
    rows: list[tuple] = []
    for i in range(n_layers):
        layer = f"layer_{i:03d}"
        nt = rng.randint(50, 1000)
        nc = rng.randint(50, 1000)
        rows.append((layer, "treatment", int(rng.random() * nt * 0.6), nt))
        rows.append((layer, "control", int(rng.random() * nc * 0.6), nc))
    rows += [("zero_event", "treatment", 0, 300), ("zero_event", "control", 40, 300)]
    rows += [("single_sample", "treatment", 1, 1), ("single_sample", "control", 0, 0)]
    return rows


def split_by_layer(rows: list[tuple]) -> dict[str, list[tuple]]:
    shards: dict[str, list[tuple]] = {}
    for row in rows:
        shards.setdefault(row[0], []).append(row)
    return shards


def main() -> int:
    rows = build_demo_table()
    batch_report = StratifiedRisk().update(rows).result()

    shards = split_by_layer(rows)
    order = list(shards)
    random.Random(123).shuffle(order)

    stream = StratifiedRisk()
    calls = 0
    rng = random.Random(456)
    for layer in order:
        shard = shards[layer]
        idx = 0
        while idx < len(shard):
            size = rng.randint(1, len(shard) - idx)
            stream.update(shard[idx:idx + size])
            calls += 1
            idx += size

    stream_report = stream.result()
    equivalent = stream_report == batch_report
    print(f"表记录数={len(rows)} 层分片={len(shards)} update 次数={calls}")
    print(f"流式乱序报告与整表一次计算完全一致: {equivalent}")
    print(f"层数={stream_report['layer_count']} 单元数={stream_report['cell_count']}")
    print("状态分布:", stream_report["status_counts"])
    for name in ("zero_event", "single_sample"):
        layer = next(l for l in stream_report["layers"] if l["layer"] == name)
        comp = layer["comparisons"][0]
        print(
            f"边界层 {name}: status={comp['status']} direction={comp['direction']} "
            f"CI=[{comp['ci_low']:.6f}, {comp['ci_high']:.6f}]"
        )
    return 0 if equivalent else 1


if __name__ == "__main__":
    raise SystemExit(main())
