"""命令行入口：``python -m stratified_risk analyze <table>``。"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional, Sequence

from .accumulator import StratifiedRisk
from .errors import RiskDataError
from .io import iter_table_tuples
from .report import report_to_json


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stratified_risk",
        description="分层风险比较：稀疏流式聚合，乱序分片与整表一次计算一致。",
    )
    sub = parser.add_subparsers(dest="command")

    analyze = sub.add_parser("analyze", help="分析 CSV/JSONL/JSON 事件表并输出 JSON 报告")
    analyze.add_argument("path", help="事件表路径（.csv/.jsonl/.json）")
    analyze.add_argument("--format", choices=["auto", "csv", "jsonl", "json"], default="auto")
    analyze.add_argument("--layer-col", help="层列名（默认自动识别 layer/stratum/分层 等）")
    analyze.add_argument("--category-col", help="类别/组列名（默认自动识别 group/category/类别 等）")
    analyze.add_argument("--events-col", help="事件计数列名")
    analyze.add_argument("--exposure-col", help="暴露计数/样本量列名")
    analyze.add_argument("--reference", help="对照类别标签（RR 分母臂）")
    analyze.add_argument("--pair", help="显式比较方向，形如 'treatment,control'（分子,分母）")
    analyze.add_argument("--confidence", type=float, default=0.95, help="置信水平，默认 0.95")
    analyze.add_argument("--output", help="把 JSON 报告写入文件；默认输出到标准输出")
    analyze.add_argument("--quiet", action="store_true", help="不输出进度信息到 stderr")

    bench = sub.add_parser("benchmark", help="运行吞吐与资源基准")
    bench.add_argument("--records", type=int, default=5_000_000)
    bench.add_argument("--batch-size", type=int, default=1_000_000)
    bench.add_argument("--output", default="artifacts/benchmark-report.json")
    bench.add_argument("--require-throughput", type=float, default=5_000_000)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "benchmark":
        from .benchmark import run_benchmark

        report = run_benchmark(
            total_records=args.records,
            batch_size=args.batch_size,
            required_rate=args.require_throughput,
        )
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            from pathlib import Path

            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            Path(args.output).write_text(text + "\n", encoding="utf-8")
            print(f"benchmark report -> {args.output}")
        else:
            print(text)
        return 0 if report["gates"]["throughput_passed"] else 1

    if args.command != "analyze":
        parser.print_help()
        return 0

    overrides = {
        "layer": args.layer_col,
        "category": args.category_col,
        "events": args.events_col,
        "exposure": args.exposure_col,
    }
    overrides = {key: value for key, value in overrides.items() if value}
    pair = None
    if args.pair:
        parts = [part.strip() for part in args.pair.split(",")]
        if len(parts) != 2 or not all(parts):
            print("--pair 必须是 '分子类别,分母类别' 形式", file=sys.stderr)
            return 2
        pair = (parts[0], parts[1])

    tool = StratifiedRisk(confidence=args.confidence, reference=args.reference, pair=pair)
    try:
        tool.update(iter_table_tuples(args.path, fmt=args.format, overrides=overrides))
    except RiskDataError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    report = tool.result()
    text = report_to_json(report)
    if args.output:
        from pathlib import Path

        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        if not args.quiet:
            print(
                f"layers={report['layer_count']} cells={report['cell_count']} "
                f"records={report['record_count']} -> {args.output}",
                file=sys.stderr,
            )
    else:
        print(text)
    return 0
