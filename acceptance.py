#!/usr/bin/env python3
"""分层风险比较工具的端到端验收。

本脚本直接复刻题面描述的评估方式：

1. 构造一张含常规层、零事件列、单样本层、零暴露单元的确定性事件表；
2. 按层拆散成片，用固定种子乱序片序，片内再随机切块，多次 ``update`` 送入
   同一个 ``StratifiedRisk``；
3. 与整表一次计算、全局乱序、分片合并三种方式逐一比对计数与报告；
4. 用脚本内独立实现的公式交叉核对 RR 区间上下界；
5. 断言零事件/单样本/负计数等边界的明确结果；
6. 测量稀疏状态随实际 ``(layer, category)`` 组合的线性增长；
7. 读取或运行吞吐基准，核对 5,000,000 条/秒闸门。

产物：``artifacts/acceptance-report.json``。任一检查失败则退出码为 1。
"""

from __future__ import annotations

import json
import math
import random
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from stratified_risk import RiskDataError, StratifiedRisk  # noqa: E402
from stratified_risk.stats import confidence_z  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(exist_ok=True)

CHECKS: list[dict] = []


def check(name: str, ok: bool, **details) -> bool:
    entry = {"check": name, "ok": bool(ok)}
    entry.update(details)
    CHECKS.append(entry)
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}" + (f" :: {details}" if details and not ok else ""))
    return bool(ok)


def build_table(seed: int = 20261210) -> list[tuple]:
    """确定性事件表：常规层 + 题面点名的三类边界。"""
    rng = random.Random(seed)
    rows: list[tuple] = []

    for li in range(60):
        layer = f"L{li:03d}"
        nt = rng.randint(30, 2000)
        nc = rng.randint(30, 2000)
        pt = rng.uniform(0.05, 0.7)
        pc = rng.uniform(0.05, 0.7)
        et = min(nt, int(round(pt * nt)))
        ec = min(nc, int(round(pc * nc)))
        rows.append((layer, "treatment", et, nt))
        rows.append((layer, "control", ec, nc))

    # 手工可核对的教科书样例
    rows += [("HAND_2X", "treatment", 80, 100), ("HAND_2X", "control", 40, 100)]
    # 零事件列（分子臂 / 分母臂 / 双零）
    rows += [("ZERO_T", "treatment", 0, 500), ("ZERO_T", "control", 120, 500)]
    rows += [("ZERO_C", "treatment", 90, 300), ("ZERO_C", "control", 0, 300)]
    rows += [("BOTH_ZERO", "treatment", 0, 80), ("BOTH_ZERO", "control", 0, 80)]
    # 单样本层：整层总暴露为 1（另一臂为显式零暴露单元）
    rows += [("SINGLE", "treatment", 1, 1), ("SINGLE", "control", 0, 0)]
    # 极端单样本：只有一个类别、一条记录；不得伪造对照单元
    rows += [("ALONE", "X", 1, 1)]
    # 个体行形态（3 元组）混在同一张逻辑表里时由独立工具实例处理；
    # 这里额外给一个字典/CSV 路径在测试套件覆盖，验收主表统一用聚合 4 元组。
    return rows


def reference_nested_counts(rows: list[tuple]) -> dict:
    nested: dict = {}
    for layer, category, events, exposure in rows:
        layer_map = nested.setdefault(layer, {})
        cell = layer_map.setdefault(category, [0, 0])
        cell[0] += events
        cell[1] += exposure
    return nested


def ref_compare_stats(et, nt, ec, nc, level: float = 0.95) -> dict:
    """验收侧独立公式实现（与包内 stats 同定义、不同代码路径）。"""
    z = confidence_z(level)
    raw = et > 0 and ec > 0 and nt > 0 and nc > 0
    if raw:
        lr = math.log((et / nt) / (ec / nc))
        se = math.sqrt(max(1.0 / et - 1.0 / nt + 1.0 / ec - 1.0 / nc, 0.0))
        return {
            "ci_low": math.exp(lr - z * se),
            "ci_high": math.exp(lr + z * se),
            "corrected": False,
        }
    c = 0.5
    et2, nt2 = et + c, nt + 2 * c
    ec2, nc2 = ec + c, nc + 2 * c
    lr = math.log((et2 / nt2) / (ec2 / nc2))
    se = math.sqrt(max(1.0 / et2 - 1.0 / nt2 + 1.0 / ec2 - 1.0 / nc2, 0.0))
    return {
        "ci_low": math.exp(lr - z * se),
        "ci_high": math.exp(lr + z * se),
        "corrected": True,
    }


def resource_probe(n_layers: int, n_categories: int, rows_per_combo: int, seed: int):
    rng = random.Random(seed)
    rows = []
    for li in range(n_layers):
        layer = f"R{li:06d}"
        for ci in range(n_categories):
            category = f"K{ci}"
            for _ in range(rows_per_combo):
                rows.append((layer, category, rng.randrange(0, 6), rng.randint(1, 25)))
    tool = StratifiedRisk()
    start = time.perf_counter()
    tool.update(rows)
    elapsed = time.perf_counter() - start
    return tool, len(rows), elapsed


def load_or_run_benchmark_gate() -> dict:
    report_path = ARTIFACTS / "benchmark-report.json"
    if report_path.exists():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            gate = data.get("gates", {})
            return {
                "source": str(report_path.relative_to(ROOT)),
                "median_rate": data.get("gate_runs", {}).get(
                    "median_update_rate_per_second",
                    data.get("primary_agg", {}).get("median_update_rate_per_second"),
                ),
                "gate_runs_rates": data.get("gate_runs", {}).get("rates_per_second"),
                "diagnostic_1m_median_rate": data.get("primary_agg", {}).get(
                    "median_update_rate_per_second"
                ),
                "required": data.get("gate", {}).get("required_rate_per_second", 5_000_000),
                "passed": bool(gate.get("throughput_passed")),
            }
        except (json.JSONDecodeError, OSError):
            pass
    from stratified_risk.benchmark import run_benchmark

    data = run_benchmark(total_records=3_000_000, batch_size=1_000_000)
    return {
        "source": "inline-run_benchmark(3M)",
        "median_rate": data["primary_agg"]["median_update_rate_per_second"],
        "required": data["gate"]["required_rate_per_second"],
        "passed": data["gates"]["throughput_passed"],
    }


def main() -> int:
    started = time.perf_counter()
    failures_before = len(CHECKS)
    try:
        rows = build_table()
        print(f"事件表记录数: {len(rows)}，层数: {len({r[0] for r in rows})}")

        # 1) 计数与独立参考实现完全一致
        ref_counts = reference_nested_counts(rows)
        one_shot = StratifiedRisk()
        one_shot.update(rows)
        check(
            "counts_match_independent_reference",
            one_shot.counts() == ref_counts,
            cells=one_shot.cell_count,
            records=one_shot.record_count,
        )
        check("record_count_exact", one_shot.record_count == len(rows))

        report_one = one_shot.result()
        check("json_strict_serializable",
              bool(json.dumps(report_one, ensure_ascii=False, allow_nan=False)))

        # 2) 按层拆散 + 乱序片序 + 片内随机切块，送入同一个工具
        shards: dict = {}
        for row in rows:
            shards.setdefault(row[0], []).append(row)
        layer_order = list(shards.keys())
        rng = random.Random(20261210)
        rng.shuffle(layer_order)
        shuffled_tool = StratifiedRisk()
        update_calls = 0
        for layer in layer_order:
            shard = list(shards[layer])
            rng.shuffle(shard)
            idx = 0
            while idx < len(shard):
                size = rng.randint(1, max(1, len(shard) - idx))
                shuffled_tool.update(shard[idx:idx + size])
                update_calls += 1
                idx += size
        report_shuffled = shuffled_tool.result()
        check("shuffled_chunked_report_equals_whole_table",
              report_shuffled == report_one,
              update_calls=update_calls, shards=len(shards))
        check("shuffled_counts_exact", shuffled_tool.counts() == ref_counts)

        # 3) 全局乱序整表
        global_shuffled = list(rows)
        random.Random(99).shuffle(global_shuffled)
        report_global = StratifiedRisk().update(global_shuffled).result()
        check("global_row_shuffle_equivalent", report_global == report_one)

        # 4) 每个层分片各自聚合后 merge
        merged = StratifiedRisk()
        for shard in shards.values():
            merged.merge(StratifiedRisk().update(shard))
        check("shard_merge_equivalent", merged.result() == report_one)

        # 5) 区间上下界与独立公式交叉核对（所有可比较单元）
        numeric_mismatches = []
        checked_comparisons = 0
        for comp in report_one["comparisons"]:
            if comp["status"] == "missing_cell":
                continue
            et, ec = comp["events"]
            nt, nc = comp["exposure"]
            expected = ref_compare_stats(et, nt, ec, nc, report_one["confidence"])
            checked_comparisons += 1
            for field, expected_value in (("ci_low", expected["ci_low"]),
                                          ("ci_high", expected["ci_high"])):
                actual = comp[field]
                if actual is None or not math.isfinite(actual):
                    numeric_mismatches.append((comp["layer"], field, actual, expected_value))
                elif abs(actual - expected_value) > 1e-9 * max(1.0, abs(expected_value)):
                    numeric_mismatches.append((comp["layer"], field, actual, expected_value))
            if not (comp["ci_low"] <= comp["ci_high"]):
                numeric_mismatches.append((comp["layer"], "order", comp["ci_low"], comp["ci_high"]))
        check("interval_bounds_match_independent_formula",
              not numeric_mismatches,
              comparisons_checked=checked_comparisons,
              mismatches=numeric_mismatches[:5])

        # 6) 手工样例与方向
        hand = next(c for c in report_one["comparisons"] if c["layer"] == "HAND_2X")
        check("hand_rr_is_2", abs(hand["risk_ratio"] - 2.0) < 1e-12, rr=hand["risk_ratio"])
        check("hand_ci_textbook",
              abs(hand["ci_low"] - 1.543) < 2e-3 and abs(hand["ci_high"] - 2.592) < 2e-3,
              ci=[hand["ci_low"], hand["ci_high"]])
        check("hand_direction_higher", hand["direction"] == "higher")

        by_layer = {layer["layer"]: layer for layer in report_one["layers"]}

        zt = next(c for c in by_layer["ZERO_T"]["comparisons"])
        check("zero_event_numerator_explicit",
              zt["status"] == "zero_event" and zt["risk_ratio"] == 0.0
              and zt["direction"] == "lower"
              and zt["interval_corrected"] and math.isfinite(zt["ci_low"])
              and zt["ci_low"] > 0 and zt["ci_high"] > zt["ci_low"],
              status=zt["status"], ci=[zt["ci_low"], zt["ci_high"]])

        zc = next(c for c in by_layer["ZERO_C"]["comparisons"])
        check("zero_event_denominator_explicit",
              zc["status"] == "zero_event" and zc["risk_ratio"] is None
              and zc["risk_ratio_infinite"] and zc["direction"] == "higher"
              and math.isfinite(zc["ci_high"]),
              status=zc["status"], ci=[zc["ci_low"], zc["ci_high"]])

        bz = next(c for c in by_layer["BOTH_ZERO"]["comparisons"])
        check("both_zero_explicit_equal",
              bz["direction"] == "equal" and bz["risk_ratio"] is None
              and math.isfinite(bz["ci_high"]))

        single = next(c for c in by_layer["SINGLE"]["comparisons"])
        check("single_sample_layer_explicit",
              single["status"] == "single_sample" and single["single_sample"]
              and math.isfinite(single["ci_low"]) and math.isfinite(single["ci_high"]),
              status=single["status"], ci=[single["ci_low"], single["ci_high"]])

        alone_comps = by_layer["ALONE"]["comparisons"]
        check("alone_layer_does_not_fabricate_cell",
              len(by_layer["ALONE"]["groups"]) == 1
              and len(alone_comps) == 1 and alone_comps[0]["status"] == "missing_cell"
              and alone_comps[0]["ci_high"] is None
              and any("未用默认计数补全" in w for w in alone_comps[0]["warnings"]))

        # 7) 负计数必须明确报错（元组与字典两条路径）
        negative_cases = [
            ("agg_negative_events", lambda: StratifiedRisk().update([("L", "G", -1, 10)])),
            ("agg_negative_exposure", lambda: StratifiedRisk().update([("L", "G", 1, -5)])),
            ("binary_negative", lambda: StratifiedRisk().update([("L", "G", -1)])),
            ("dict_negative", lambda: StratifiedRisk().update(
                [{"layer": "L", "category": "G", "events": -2, "exposure": 10}])),
        ]
        neg_ok = True
        neg_details = []
        for name, fn in negative_cases:
            try:
                fn()
                neg_ok = False
                neg_details.append({"case": name, "raised": False})
            except RiskDataError as exc:
                neg_details.append({"case": name, "raised": True, "message": str(exc)})
        check("negative_counts_raise_explicit_error", neg_ok, cases=neg_details)

        # 8) 空工具没有默认层/单元
        empty = StratifiedRisk().result()
        check("empty_project_has_no_default_cells",
              empty["layer_count"] == 0 and empty["cell_count"] == 0
              and empty["layers"] == [] and empty["comparisons"] == [])

        # 9) 资源只随实际组合数线性增长
        small, n_small, t_small = resource_probe(200, 2, rows_per_combo=20, seed=11)
        large, n_large, t_large = resource_probe(20000, 2, rows_per_combo=20, seed=12)
        bytes_small = small.state_bytes()
        bytes_large = large.state_bytes()
        ratio = bytes_large / bytes_small
        check("sparse_combos_exact_small", small.cell_count == 400, cells=small.cell_count)
        check("sparse_combos_exact_large", large.cell_count == 40_000, cells=large.cell_count)
        check("state_grows_linearly_with_combos", 70 <= ratio <= 140,
              bytes_small=bytes_small, bytes_large=bytes_large,
              ratio=round(ratio, 2),
              bytes_per_cell_small=round(bytes_small / small.cell_count, 1),
              bytes_per_cell_large=round(bytes_large / large.cell_count, 1),
              ingest_rate_large_mps=round(n_large / t_large / 1e6, 2))

        # 10) 吞吐闸门（读取 benchmark 报告或内联运行）
        gate = load_or_run_benchmark_gate()
        check("throughput_at_least_5m_per_update", gate["passed"], **gate)

    except Exception as exc:  # 验收脚本自身的意外错误也要落报告
        traceback.print_exc()
        CHECKS.append({"check": "acceptance_exception", "ok": False,
                       "error": repr(exc), "traceback": traceback.format_exc()[-2000:]})

    failures = [c for c in CHECKS if not c["ok"]]
    report = {
        "component": "stratified-risk",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "all_ok": not failures,
        "total_checks": len(CHECKS),
        "failures": len(failures),
        "checks": CHECKS,
    }
    out = ARTIFACTS / "acceptance-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n验收报告 -> {out}")
    print(f"检查 {len(CHECKS)} 项，失败 {len(failures)} 项，all_ok={report['all_ok']}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
