#!/usr/bin/env python3
"""快速开始：流式喂入 + 整表结果 + JSON 输出。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stratified_risk import StratifiedRisk


def main() -> None:
    tool = StratifiedRisk(confidence=0.95)

    # 聚合记录：(层, 类别, 事件数, 暴露数)；也支持 (层, 类别, 0/1) 个体行和字典行。
    # 评估时这些分片会按层拆开并乱序到达，这里演示任意顺序、任意批次边界。
    shard_a = [
        ("age_18_39", "treatment", 80, 100),
        ("age_18_39", "control", 40, 100),
    ]
    shard_b = [
        ("age_40_64", "treatment", 120, 400),
        ("age_40_64", "control", 90, 400),
    ]
    shard_c = [
        ("age_65_plus", "treatment", 0, 120),   # 零事件列
        ("age_65_plus", "control", 30, 120),
        ("solo", "treatment", 1, 1),            # 单样本层
    ]

    for shard in (shard_c, shard_a, shard_b):  # 故意乱序
        tool.update(shard)

    report = tool.result()
    for comp in report["comparisons"]:
        def fmt(value):
            return f"{value:.4f}" if isinstance(value, (int, float)) else str(value)
        print(
            f"{comp['layer']:12s} {comp['numerator_category']} vs "
            f"{comp['denominator_category']} -> direction={comp['direction']:11s} "
            f"RR={comp['risk_ratio']} "
            f"95%CI=[{fmt(comp['ci_low'])}, {fmt(comp['ci_high'])}] "
            f"status={comp['status']} method={comp['ci_method']}"
        )

    print("\nJSON 报告（严格、无 NaN/Infinity）:")
    print(tool.to_json(indent=2)[:1200] + "\n...")


if __name__ == "__main__":
    main()
