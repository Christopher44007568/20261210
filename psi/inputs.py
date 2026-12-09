"""Normalize the several input shapes accepted by the PSI component.

Accepted column containers:

* ``{feature_name: [values, ...]}`` mapping;
* list of row mappings ``[{"age": 1.0, ...}, ...]``;
* list/tuple of row sequences ``[[1.0, 2.0], ...]`` with ``feature_names``;
* a single numeric sequence (treated as the default feature).

Only structural reshaping happens here; values are not filtered, sampled or
re-ordered.  Missing tokens (``None``, empty string, ``"nan"``/``"null"``
case-insensitive) become ``None`` so histogram state counts them as invalid
rather than silently dropping them.
"""

from __future__ import annotations
from typing import Any, Mapping, Sequence

MISSING_TOKENS = {"", "nan", "nat", "none", "null", "na", "n/a", ".", "?"}


def normalize_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        token = value.strip().lower()
        if token in MISSING_TOKENS:
            return None
        try:
            return float(token)
        except ValueError:
            raise TypeError(f"PSI features are numeric; cannot parse {value!r} as a number")
    return value


def normalize_column(values: Sequence[Any]) -> list[Any]:
    return [normalize_value(v) for v in values]


def as_columns(
    data: Any,
    feature_names: Sequence[str] | None = None,
    *,
    default_name: str = "feature_0",
) -> dict[str, list[Any]]:
    """Return an ordered ``{feature_name: column_values}`` dict."""
    if data is None:
        raise ValueError("data is empty")

    # Single numeric column (list/tuple of numbers, possibly None/NaN).
    if isinstance(data, (list, tuple)) and (
        len(data) == 0 or not isinstance(data[0], (list, tuple, Mapping))
    ):
        name = feature_names[0] if feature_names else default_name
        if feature_names and len(feature_names) != 1:
            raise ValueError("a single sequence requires exactly one feature name")
        return {name: normalize_column(data)}

    # Mapping of feature -> column.
    if isinstance(data, Mapping):
        columns: dict[str, list[Any]] = {}
        for key, values in data.items():
            columns[str(key)] = normalize_column(values)
        return columns

    # Rows: list of mappings.
    if isinstance(data, (list, tuple)) and data and isinstance(data[0], Mapping):
        names = list(feature_names) if feature_names else list(data[0].keys())
        columns = {str(name): [] for name in names}
        for row in data:
            for name in names:
                if name not in row and str(name) not in row:
                    columns[str(name)].append(None)
                else:
                    key = name if name in row else str(name)
                    columns[str(name)].append(normalize_value(row[key]))
        return columns

    # Rows: sequence of sequences.
    if isinstance(data, (list, tuple)) and data and isinstance(data[0], (list, tuple)):
        width = len(data[0])
        names = list(feature_names) if feature_names else [f"feature_{i}" for i in range(width)]
        if len(names) != width:
            raise ValueError(f"feature_names length {len(names)} != row width {width}")
        columns = {str(name): [] for name in names}
        for row in data:
            if len(row) != width:
                raise ValueError(f"ragged row: expected width {width}, got {len(row)}")
            for name, value in zip(names, row):
                columns[str(name)].append(normalize_value(value))
        return columns

    raise TypeError(f"unsupported PSI input shape: {type(data).__name__}")


def merge_columns(columns_list: Sequence[Mapping[str, Sequence[Any]]]) -> dict[str, list[Any]]:
    """Concatenate already-normalized column mappings (batch union)."""
    merged: dict[str, list[Any]] = {}
    for columns in columns_list:
        for name, values in columns.items():
            merged.setdefault(name, []).extend(values)
    return merged
