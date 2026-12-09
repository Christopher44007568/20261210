"""Parsing and validation for rows supplied as sequences or mappings."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence


MISSING_TOKENS = frozenset(
    {"", "nan", "nat", "none", "null", "na", "n/a", ".", "?", "missing", "<na>"}
)
ID_KEYS = frozenset(
    {"id", "sample_id", "uid", "row_id", "key", "name", "_id"}
)
WEIGHT_KEYS = frozenset(
    {"weight", "weights", "w", "sample_weight", "case_weight"}
)
VALUE_KEYS = frozenset(
    {"values", "features", "feature_values", "vector", "x", "data"}
)
META_KEYS = ID_KEYS | WEIGHT_KEYS
DATASET_KEYS = ("rows", "samples", "records", "data", "features", "values", "x")


@dataclass(frozen=True)
class Sample:
    """One occurrence of a sample. Duplicate values remain distinct objects."""

    uid: str
    index: int
    values: tuple[float | None, ...]
    weight: float


def is_missing_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return math.isnan(value)
    if isinstance(value, str):
        return value.strip().lower() in MISSING_TOKENS
    return False


def parse_number(value: Any, field_name: str = "feature") -> float | None:
    """Parse one numeric cell; missing tokens and NaN become ``None``."""

    if is_missing_value(value):
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        result = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if text.lower() in MISSING_TOKENS:
            return None
        try:
            result = float(text)
        except ValueError as exc:
            raise ValueError(f"{field_name} contains non-numeric value: {value!r}") from exc
    else:
        raise TypeError(f"{field_name} has unsupported type {type(value).__name__}")
    if math.isnan(result):
        return None
    if math.isinf(result):
        raise ValueError(f"{field_name} must be finite; got {value!r}")
    return result


def parse_weight(value: Any) -> float:
    if value is None:
        return 1.0
    result = parse_number(value, "weight")
    if result is None:
        raise ValueError("sample weight cannot be missing")
    if result < 0.0:
        raise ValueError(f"sample weight must be non-negative; got {result}")
    return result


def _is_string_sequence(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and not isinstance(value, (str, bytes))


def _is_columnar_mapping(payload: Mapping[Any, Any]) -> bool:
    columns = [
        value
        for key, value in payload.items()
        if key not in META_KEYS and _is_string_sequence(value)
    ]
    if not columns:
        return False
    lengths = {len(column) for column in columns}
    return len(lengths) == 1


def _columnar_rows(payload: Mapping[Any, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    feature_keys = [
        str(key)
        for key, value in payload.items()
        if key not in META_KEYS and _is_string_sequence(value)
    ]
    id_key = next((key for key in ID_KEYS if key in payload), None)
    weight_key = next((key for key in WEIGHT_KEYS if key in payload), None)
    length = len(payload[feature_keys[0]])
    rows: list[dict[str, Any]] = []
    for position in range(length):
        row: dict[str, Any] = {
            name: payload[name][position] for name in feature_keys
        }
        if id_key is not None:
            row["id"] = payload[id_key][position]
        if weight_key is not None:
            row["weight"] = payload[weight_key][position]
        rows.append(row)
    return feature_keys, rows


def _coerce_payload(rows: Any, feature_names: Sequence[str] | None) -> tuple[list[str] | None, list[Any]]:
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except json.JSONDecodeError as exc:
            raise ValueError("input string must be JSON") from exc

    top_names = [str(name) for name in feature_names] if feature_names else None

    if isinstance(rows, Mapping):
        for key in DATASET_KEYS:
            container = rows.get(key)
            if _is_string_sequence(container) and container and all(
                isinstance(item, (Mapping, list, tuple)) for item in container
            ):
                supplied_names = rows.get("feature_names") or rows.get("columns")
                if top_names is None and supplied_names is not None:
                    top_names = [str(name) for name in supplied_names]
                return top_names, list(container)
        if _is_columnar_mapping(rows):
            names, table_rows = _columnar_rows(rows)
            return top_names or names, table_rows
        if hasattr(rows, "to_dict") and hasattr(rows, "columns"):
            columns = [str(column) for column in rows.columns]  # type: ignore[attr-defined]
            return top_names or columns, rows.to_dict("records")  # type: ignore[attr-defined]
        return top_names, [rows]

    if not _is_string_sequence(rows):
        try:
            rows = list(rows)
        except TypeError as exc:
            raise TypeError("rows must be an iterable of samples") from exc
    return top_names, list(rows)


def _extract_parts(
    row: Any, explicit_names: Sequence[str] | None
) -> tuple[Any, Any, tuple[Any, ...], list[str] | None]:
    if isinstance(row, Sample):
        return row.uid, row.weight, row.values, None

    if isinstance(row, Mapping):
        uid_raw = next((row[key] for key in ID_KEYS if key in row), None)
        weight_raw = next((row[key] for key in WEIGHT_KEYS if key in row), None)
        for key in VALUE_KEYS:
            value = row.get(key)
            if _is_string_sequence(value):
                return uid_raw, weight_raw, tuple(value), None
        if explicit_names is not None:
            return (
                uid_raw,
                weight_raw,
                tuple(row.get(name) for name in explicit_names),
                None,
            )
        inferred = [str(key) for key in row.keys() if key not in META_KEYS]
        return uid_raw, weight_raw, tuple(row[key] for key in inferred), inferred

    if _is_string_sequence(row):
        if len(row) >= 2 and isinstance(row[0], str) and _is_string_sequence(row[1]):
            weight_raw = row[2] if len(row) > 2 else None
            return row[0], weight_raw, tuple(row[1]), None
        if (
            len(row) == 2
            and _is_string_sequence(row[0])
            and isinstance(row[1], (int, float))
            and not isinstance(row[1], bool)
        ):
            return None, row[1], tuple(row[0]), None
        return None, None, tuple(row), None

    raise TypeError(f"unsupported sample row type: {type(row).__name__}")


def normalize_samples(
    rows: Any,
    feature_names: Sequence[str] | None = None,
    weights: Sequence[Any] | None = None,
    ids: Sequence[Any] | None = None,
) -> tuple[list[str], list[Sample]]:
    """Normalize flexible tabular input into validated ``Sample`` objects."""

    explicit_names, raw_rows = _coerce_payload(rows, feature_names)
    count = len(raw_rows)

    weight_overrides: list[Any] | None = None
    if weights is not None:
        if isinstance(weights, (int, float)) and not isinstance(weights, bool):
            weight_overrides = [float(weights)] * count
        elif _is_string_sequence(weights):
            if len(weights) != count:
                raise ValueError(f"weights length {len(weights)} != rows length {count}")
            weight_overrides = list(weights)
        else:
            weight_overrides = list(weights)
            if len(weight_overrides) != count:
                raise ValueError(f"weights length {len(weight_overrides)} != rows length {count}")

    id_overrides: list[Any] | None = None
    if ids is not None:
        if isinstance(ids, str):
            raise ValueError("ids must be a sequence, not a single string")
        if not _is_string_sequence(ids):
            ids = list(ids)
        if len(ids) != count:
            raise ValueError(f"ids length {len(ids)} != rows length {count}")
        id_overrides = list(ids)

    parsed_rows: list[tuple[Any, Any, tuple[Any, ...], list[str] | None]] = []
    inferred_names: list[str] | None = explicit_names
    for row in raw_rows:
        parts = _extract_parts(row, explicit_names)
        parsed_rows.append(parts)
        if inferred_names is None and parts[3] is not None:
            inferred_names = parts[3]

    if inferred_names is not None:
        names = list(inferred_names)
    else:
        max_width = max((len(parts[2]) for parts in parsed_rows), default=0)
        names = [f"feature_{index}" for index in range(max_width)]

    dimension = len(names)
    samples: list[Sample] = []
    for position, (uid_raw, weight_raw, raw_values, _) in enumerate(parsed_rows):
        raw_row = raw_rows[position]
        if (
            explicit_names is None
            and inferred_names is not None
            and isinstance(raw_row, Mapping)
            and not any(key in raw_row for key in VALUE_KEYS)
        ):
            uid_raw, weight_raw, raw_values, _ = _extract_parts(raw_row, names)
        if id_overrides is not None:
            uid_raw = id_overrides[position]
        if weight_overrides is not None:
            weight_raw = weight_overrides[position]

        if len(raw_values) > dimension:
            raise ValueError(
                f"row {position} has {len(raw_values)} values but {dimension} feature names"
            )
        padded = list(raw_values) + [None] * (dimension - len(raw_values))
        values = tuple(parse_number(value, f"{names[column]} in row {position}")
                         for column, value in enumerate(padded))
        weight = parse_weight(weight_raw if weight_raw is not None else 1.0)
        uid = f"row-{position:06d}" if uid_raw is None else str(uid_raw)
        samples.append(Sample(uid=uid, index=position, values=values, weight=weight))

    return names, samples
