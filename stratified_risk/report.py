"""把稀疏整数计数组装成确定性的分层风险报告。"""

from __future__ import annotations

import json
from typing import Any, Optional

from .stats import comparison_stats, confidence_z, wilson_interval

CONTROL_LABELS = {
    "control", "controls", "ctrl", "baseline", "placebo", "reference", "ref",
    "standard", "对照", "对照组", "对照组别", "基线", "安慰剂", "参照", "对照臂",
}
TREATMENT_LABELS = {
    "treatment", "treated", "treat", "test", "testing", "intervention",
    "experiment", "experimental", "active", "drug", "treatment_group", "tx",
    "处理", "处理组", "干预", "干预组", "实验", "实验组", "试验组", "治疗组",
}


def _label_key(value: Any) -> str:
    return str(value).strip().lower()


def sort_key(value: Any):
    """确定性排序：整数按数值，其余按字符串；避免 int/str 混排报错。"""
    if isinstance(value, bool):
        return (0, int(value), "")
    if isinstance(value, int):
        return (0, value, "")
    return (1, 0, str(value))


def _is_control(value: Any) -> bool:
    text = _label_key(value)
    if text in CONTROL_LABELS:
        return True
    if value == 0 or text in ("0", "0.0"):
        return True
    return False


def _is_treatment(value: Any) -> bool:
    text = _label_key(value)
    if text in TREATMENT_LABELS:
        return True
    if value == 1 or text in ("1", "1.0"):
        return True
    return False


def choose_pairs(categories: list, reference: Any = None, pair: Optional[tuple] = None) -> list[tuple[Any, Any]]:
    """决定层内比较方向 ``(numerator, denominator)``，结果只依赖类别集合。

    优先级：显式 ``pair`` > 显式 ``reference`` > 常规标签自动识别
    （treatment vs control、1 vs 0）> 排序后的稳定默认方向。
    """
    cats = sorted(categories, key=sort_key)
    if pair is not None:
        return [(pair[0], pair[1])]

    if reference is not None:
        if reference in cats:
            return [(category, reference) for category in cats if category != reference]
        if len(cats) == 1:
            # 显式参照缺失但层内只有一个类别：仍给出指向该参照的 missing_cell。
            return [(cats[0], reference)]
        # 显式 reference 在多类别层中不存在时不伪造，落入自动识别。

    if len(cats) == 1:
        # 只有一个实际出现的类别：不伪造对照单元，给出显式 missing_cell 比较。
        return [(cats[0], None)]

    control = next((c for c in cats if _is_control(c)), None)
    treatment = next((c for c in cats if _is_treatment(c)), None)

    if treatment is not None and control is not None and treatment != control:
        others = [c for c in cats if c not in (treatment, control)]
        if not others:
            return [(treatment, control)]
        return [(treatment, control)] + [(treatment, c) for c in others]
    if control is not None:
        return [(c, control) for c in cats if c != control]
    if treatment is not None:
        return [(treatment, c) for c in cats if c != treatment]

    if len(cats) == 2:
        return [(cats[0], cats[1])]
    if len(cats) > 2:
        # 无约定标签时，以排序最小类别为参照，其余依次比较；方向在输出中显式给出。
        return [(c, cats[0]) for c in cats[1:]]
    return []


def _group_view(category: Any, cell: list[int], z: float) -> dict:
    events, exposure = cell[0], cell[1]
    low, high = wilson_interval(events, exposure, z)
    return {
        "category": category,
        "events": events,
        "exposure": exposure,
        "risk": (events / exposure if exposure > 0 else None),
        "risk_ci_low": low,
        "risk_ci_high": high,
        "risk_ci_method": "wilson_score",
        "zero_event": events == 0,
        "zero_exposure": exposure == 0,
        "count_anomaly": ("events_exceed_exposure" if events > exposure else None),
    }


def _comparison_view(layer: Any, numerator: Any, denominator: Any,
                     cells: dict, confidence: float) -> dict:
    num_cell = cells.get(numerator)
    den_cell = cells.get(denominator)
    base = {
        "layer": layer,
        "numerator_category": numerator,
        "denominator_category": denominator,
        "orientation": f"risk({numerator}) / risk({denominator})",
    }
    if num_cell is None or den_cell is None:
        missing = [
            side for side, cell in (("numerator", num_cell), ("denominator", den_cell))
            if cell is None
        ]
        base.update({
            "events": [num_cell[0] if num_cell else None, den_cell[0] if den_cell else None],
            "exposure": [num_cell[1] if num_cell else None, den_cell[1] if den_cell else None],
            "risk_numerator": None,
            "risk_denominator": None,
            "risk_ratio": None,
            "risk_ratio_kind": "missing_cell",
            "risk_ratio_infinite": False,
            "risk_difference": None,
            "direction": "indeterminate",
            "direction_sign": None,
            "ci_level": confidence,
            "ci_method": None,
            "interval_corrected": False,
            "ci_low": 0.0,
            "ci_high": None,
            "rr_ci_low": 0.0,
            "rr_ci_high": None,
            "rd_ci_low": None,
            "rd_ci_high": None,
            "rd_ci_method": None,
            "status": "missing_cell",
            "zero_event_sides": [],
            "zero_exposure_sides": [],
            "single_sample": False,
            "lower": 0.0,
            "upper": None,
            "point": None,
            "warnings": [f"比较缺少单元: {', '.join(missing)}；未用默认计数补全"],
        })
        return base

    stats = comparison_stats(num_cell[0], num_cell[1], den_cell[0], den_cell[1], confidence)
    warnings: list[str] = []
    if stats["status"] == "zero_event":
        warnings.append("存在零事件列，RR 原始对数区间未定义，已使用 Haldane-Anscombe 0.5 修正")
    elif stats["status"] == "single_sample":
        warnings.append("单样本层（两臂总暴露 <= 1），区间为保守修正结果")
    elif stats["status"] == "zero_exposure":
        warnings.append("存在零暴露单元，风险不可直接定义，区间使用 Haldane-Anscombe 修正")
    if stats["interval_corrected"]:
        warnings.append("区间为加宽的保守区间（多保留 0.5 计数/格）")
    base.update(stats)
    base["events"] = [num_cell[0], den_cell[0]]
    base["exposure"] = [num_cell[1], den_cell[1]]
    # 常见命名别名，方便不同评估脚本直接取 lower/upper。
    base["lower"] = base["ci_low"]
    base["upper"] = base["ci_high"]
    base["point"] = base["risk_ratio"]
    base["warnings"] = warnings
    return base


def build_report(accumulator, confidence: float = 0.95,
                 reference: Any = None, pair: Optional[tuple] = None) -> dict:
    z = confidence_z(confidence)
    layers_out: list[dict] = []
    comparisons_flat: list[dict] = []
    status_counts: dict[str, int] = {}
    methods: set[str] = set()

    for layer in sorted(accumulator._layers.keys(), key=sort_key):
        cells = accumulator._layers[layer]
        category_keys = sorted(cells.keys(), key=sort_key)
        groups = [_group_view(category, cells[category], z) for category in category_keys]

        total_events = sum(cell[0] for cell in cells.values())
        total_exposure = sum(cell[1] for cell in cells.values())
        pairs = choose_pairs(category_keys, reference=reference, pair=pair)
        comparisons = [
            _comparison_view(layer, num, den, cells, confidence) for num, den in pairs
        ]
        for comp in comparisons:
            status_counts[comp["status"]] = status_counts.get(comp["status"], 0) + 1
            if comp.get("ci_method"):
                methods.add(comp["ci_method"])
            comparisons_flat.append(comp)

        layers_out.append({
            "layer": layer,
            "category_count": len(category_keys),
            "categories": category_keys,
            "total_events": total_events,
            "total_exposure": total_exposure,
            "single_sample_layer": total_exposure <= 1,
            "groups": groups,
            "comparisons": comparisons,
        })

    return {
        "tool": "stratified_risk",
        "version": "1.0.0",
        "confidence": confidence,
        "ci_level": confidence,
        "interval_methods": sorted(methods),
        "record_count": accumulator.record_count,
        "layer_count": len(layers_out),
        "cell_count": accumulator.cell_count,
        "status_counts": dict(sorted(status_counts.items())),
        "layers": layers_out,
        "comparisons": comparisons_flat,
    }


def report_to_json(report: dict, indent: Optional[int] = 2) -> str:
    """严格 JSON：不允许 NaN/Infinity（无限 RR 已在报告中转为 None）。"""
    return json.dumps(report, ensure_ascii=False, indent=indent, allow_nan=False)
