"""记录形态识别与归一化。

工具接受以下记录（批量传入可迭代对象）：

1. 聚合四元组 ``(layer, category, events, exposure)``：最快热路径，
   ``events``/``exposure`` 为非负整数计数；
2. 个体二元三元组 ``(layer, category, event_flag)``：每行一个暴露单元，
   ``event_flag`` 为 0/1，暴露计数按 1 累加；
3. 二元组 ``(layer, category)`` 不做猜测，直接报错（避免把未知行默认成事件或零）；
4. 字典行，列名支持中英文别名（见 ``*_ALIASES``），例如
   ``{"layer": "L1", "group": "treatment", "events": 80, "exposure": 100}``；
   只有事件标志列（0/1）而无暴露列时按个体行处理。

CSV/JSONL 文件由 :mod:`stratified_risk.io` 读成上述元组后再进入热路径。
"""

from __future__ import annotations

from typing import Any, Iterable, Iterator, Optional

from .errors import RiskDataError

LAYER_ALIASES = {
    "layer", "stratum", "strata", "layer_id", "stratum_id", "layer_name",
    "分层", "层", "层级", "层标识", "分层名",
}
CATEGORY_ALIASES = {
    "category", "category_id", "category_name", "group", "group_id", "group_name",
    "arm", "bucket", "cohort", "类别", "分类", "分组", "组别", "组", "类别标识",
    "实验组", "对照组",
}
EVENTS_ALIASES = {
    "events", "event", "event_count", "n_events", "event_total", "event_num",
    "y", "occurrences", "incidents", "事件数", "事件", "发生数", "发生事件数",
    "事件计数",
}
EXPOSURE_ALIASES = {
    "exposure", "exposures", "exposure_count", "exposure_num", "n", "n_exposure",
    "sample", "samples", "sample_count", "denominator", "total", "total_count",
    "total_n", "count", "num", "person_time", "person_times", "py",
    "暴露", "暴露数", "暴露量", "暴露计数", "样本数", "样本量", "分母", "总数",
    "计数", "人数",
}


def normalize_header(name: Any) -> str:
    return str(name).strip().lower().replace(" ", "_").replace("-", "_")


def _alias_set(aliases: set[str]) -> set[str]:
    return {normalize_header(a) for a in aliases}

_LAYER_N = _alias_set(LAYER_ALIASES)
_CATEGORY_N = _alias_set(CATEGORY_ALIASES)
_EVENTS_N = _alias_set(EVENTS_ALIASES)
_EXPOSURE_N = _alias_set(EXPOSURE_ALIASES)


def coerce_count(value: Any, field: str, *, layer=None, category=None) -> int:
    """把 CSV/JSON 里的计数转成 int；无法转换或为负数时交给累加器/这里报错。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise RiskDataError(
                f"{field} 计数不是有限整数: {value!r}", layer=layer, category=category,
                value=value,
            )
        if value.is_integer():
            return int(value)
        raise RiskDataError(
            f"{field} 计数必须是整数，收到小数 {value!r}",
            layer=layer, category=category, value=value,
        )
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            raise RiskDataError(f"{field} 计数为空字符串", layer=layer, category=category)
        try:
            return int(text)
        except ValueError:
            try:
                as_float = float(text)
            except ValueError as exc:
                raise RiskDataError(
                    f"{field} 计数无法解析为整数: {value!r}",
                    layer=layer, category=category, value=value,
                ) from exc
            if as_float.is_integer():
                return int(as_float)
            raise RiskDataError(
                f"{field} 计数必须是整数，收到 {value!r}",
                layer=layer, category=category, value=value,
            )
    raise RiskDataError(
        f"{field} 计数类型不受支持: {type(value).__name__}: {value!r}",
        layer=layer, category=category, value=value,
    )


def detect_schema(first: Any) -> str:
    if isinstance(first, dict):
        return "dict"
    if isinstance(first, (tuple, list)):
        length = len(first)
        if length == 4:
            return "agg"
        if length == 3:
            return "binary"
        if length == 2:
            raise RiskDataError(
                "二元记录 (layer, category) 缺少事件/暴露信息；"
                "请使用 (layer, category, event_flag) 或 (layer, category, events, exposure)"
            )
        raise RiskDataError(f"无法识别的记录长度 {length}，支持 3 元或 4 元序列")
    raise RiskDataError(f"无法识别的记录类型 {type(first).__name__}")


def resolve_dict_fields(row: dict, overrides: Optional[dict] = None) -> dict:
    """把规范字段映射到字典实际键名。overrides 形如 ``{'layer': '层'}``。"""
    overrides = overrides or {}
    keys = list(row.keys())
    normalized = {key: normalize_header(key) for key in keys}

    def find(aliases_n: set[str], override: Optional[str]) -> Optional[Any]:
        if override is not None:
            target = normalize_header(override)
            for key in keys:
                if normalized[key] == target or str(key) == str(override):
                    return key
        for alias in aliases_n:
            for key in keys:
                if normalized[key] == alias:
                    return key
        return None

    return {
        "layer": find(_LAYER_N, overrides.get("layer")),
        "category": find(_CATEGORY_N, overrides.get("category")),
        "events": find(_EVENTS_N, overrides.get("events")),
        "exposure": find(_EXPOSURE_N, overrides.get("exposure")),
    }


def dict_row_to_tuple(row: dict, fields: Optional[dict] = None) -> tuple:
    """字典行 -> 规范元组（聚合 4 元或个体 3 元）。"""
    if fields is None:
        fields = resolve_dict_fields(row)
    layer_key = fields["layer"]
    category_key = fields["category"]
    events_key = fields["events"]
    exposure_key = fields["exposure"]
    if layer_key is None or category_key is None:
        raise RiskDataError(
            "字典记录缺少 layer/category 列（可通过 --layer-col/--category-col 指定）",
            value=row,
        )
    layer = row[layer_key]
    category = row[category_key]

    has_events = events_key is not None and row.get(events_key) not in (None, "")
    has_exposure = exposure_key is not None and row.get(exposure_key) not in (None, "")

    if has_events and has_exposure:
        events = coerce_count(row[events_key], "events", layer=layer, category=category)
        exposure = coerce_count(row[exposure_key], "exposure", layer=layer, category=category)
        return (layer, category, events, exposure)
    if has_events and not has_exposure:
        flag = coerce_count(row[events_key], "event", layer=layer, category=category)
        if flag not in (0, 1):
            raise RiskDataError(
                f"个体事件标志必须是 0/1，收到 {flag!r}；若为计数请同时提供暴露列",
                layer=layer, category=category, value=flag,
            )
        return (layer, category, flag)
    if has_exposure and not has_events:
        raise RiskDataError(
            "记录有暴露计数但没有事件列，不能用默认 0 事件覆盖；请提供事件列",
            layer=layer, category=category, value=row,
        )
    raise RiskDataError(
        "记录缺少事件信息（需要事件列，或同时提供事件数与暴露数）",
        layer=layer, category=category, value=row,
    )


def chain_first(first: Any, rest: Iterator[Any]) -> Iterable[Any]:
    yield first
    yield from rest
