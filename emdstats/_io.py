"""Tiny dependency-free loaders for sample files and summary JSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Optional, Tuple, Union

from ._model import Distribution

__all__ = ["parse_numeric_text", "load_series", "load_distribution", "read_text"]


def read_text(source: Union[str, Path]) -> str:
    return Path(source).read_text(encoding="utf-8")


def _to_float(token: str) -> float:
    lowered = token.strip().lower()
    if lowered in {"nan", "na", "n/a", "null", "none", "nil", "missing"}:
        raise ValueError(f"missing/non-numeric token {token!r}")
    return float(token)


def parse_numeric_text(text: str) -> Tuple[List[float], Optional[List[float]]]:
    """Parse CSV/TSV/whitespace numeric text into ``(values, weights)``.

    Comma/tab-delimited rows use one field (value) or two fields
    (``value,weight``).  Whitespace text is flexible: if every fully-numeric
    line has exactly two tokens it is read as ``value weight`` pairs;
    otherwise all numeric tokens are flattened as plain samples (so a line
    like ``0.5 1.5 2.5`` is three observations).  Header rows (e.g.
    ``value,weight``) and ``#`` comments are skipped.
    """
    single_values: List[float] = []
    pair_values: List[float] = []
    pair_weights: List[float] = []
    ws_rows: List[List[float]] = []

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "," in stripped or "\t" in stripped:
            tokens = [part.strip() for part in stripped.replace("\t", ",").split(",") if part.strip()]
            delimited = True
        else:
            tokens = stripped.split()
            delimited = False
        try:
            numbers = [_to_float(token) for token in tokens]
        except ValueError:
            # Header or non-numeric row: skip.
            continue

        if delimited:
            if len(numbers) == 1:
                single_values.append(numbers[0])
            elif len(numbers) == 2:
                pair_values.append(numbers[0])
                pair_weights.append(numbers[1])
            else:
                raise ValueError(
                    f"expected 1 (value) or 2 (value,weight) columns, "
                    f"got {len(numbers)} in row {raw_line!r}"
                )
        else:
            ws_rows.append(numbers)

    ws_pair_mode = bool(ws_rows) and all(len(row) == 2 for row in ws_rows)
    if ws_pair_mode:
        for row in ws_rows:
            pair_values.append(row[0])
            pair_weights.append(row[1])
    else:
        for row in ws_rows:
            single_values.extend(row)

    if pair_values:
        # One-column rows mixed into a weighted file are treated as unit mass.
        return pair_values + single_values, pair_weights + [1.0] * len(single_values)
    return single_values, None


def _series_from_json(data: Any) -> Tuple[List[Any], Optional[List[Any]]]:
    if isinstance(data, dict):
        if "format" in data and str(data.get("format", "")).startswith("emdstats.distribution"):
            dist = Distribution.from_dict(data)
            return list(dist.xs), list(dist.ws)
        if "values" in data:
            values = list(data["values"])
            weights = list(data["weights"]) if "weights" in data else None
            if weights is None and "points" in data:
                points = data["points"]
                return [p[0] for p in points], [p[1] for p in points]
            return values, weights
        if "points" in data:
            points = data["points"]
            return [p[0] for p in points], [p[1] for p in points]
        raise ValueError("JSON object must contain 'values'/'weights' or 'points'")
    if isinstance(data, list):
        if data and all(isinstance(item, (list, tuple)) and len(item) == 2 for item in data):
            return [item[0] for item in data], [item[1] for item in data]
        return list(data), None
    raise ValueError(f"unsupported JSON input type: {type(data).__name__}")


def load_series(source: Union[str, Path]) -> Tuple[List[float], Optional[List[float]]]:
    """Load ``(values, weights)`` from a ``.json``/CSV/TSV/text file."""
    path = Path(source)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return _series_from_json(json.loads(text))
    return parse_numeric_text(text)


def load_distribution(source: Union[str, Path], **kwargs: Any) -> Distribution:
    """Load a sample/weight file (or a serialized summary JSON) as Distribution."""
    path = Path(source)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("format") == "emdstats.distribution/1":
            return Distribution.from_dict(data)
        values, weights = _series_from_json(data)
        return Distribution(values, weights, **kwargs)
    values, weights = load_series(path)
    return Distribution(values, weights, **kwargs)
