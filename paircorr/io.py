"""Input readers for CSV, JSON and JSONL tabular data.

Missing cells are represented by empty fields or the tokens ``NA``, ``N/A``,
``NaN``, ``null``, ``None``, ``.`` and ``?`` (case-insensitive).  Numeric
sentinels such as ``-999`` can be declared via ``missing_values``.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Optional, Sequence

from .core import MISSING_TOKENS


def parse_cell(text: Any, missing_values: Sequence[float] = ()) -> Any:
    """Parse one raw cell into float / None (missing) / original token."""
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return text
    if not isinstance(text, str):
        return text
    token = text.strip()
    if token == "" or token.lower() in MISSING_TOKENS:
        return None
    try:
        value = float(token)
    except ValueError:
        return token
    if value in frozenset(float(v) for v in missing_values):
        return None
    return value


def read_csv(
    path: str | Path,
    *,
    has_header: bool = True,
    variables: Optional[Sequence[str]] = None,
    missing_values: Sequence[float] = (),
    delimiter: str = ",",
) -> tuple[list[str], list[list[Any]]]:
    path = Path(path)
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        raw_rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not raw_rows:
        return list(variables or []), []
    if has_header:
        header = [cell.strip() for cell in raw_rows[0]]
        body = raw_rows[1:]
        names = list(variables) if variables is not None else header
    else:
        width = max(len(row) for row in raw_rows)
        names = list(variables) if variables is not None else [f"v{i}" for i in range(width)]
        body = raw_rows
    width = len(names)
    rows: list[list[Any]] = []
    for raw in body:
        padded = raw + [""] * (width - len(raw))
        rows.append([parse_cell(padded[i], missing_values) for i in range(width)])
    return names, rows


def _rows_from_json_object(obj: Any) -> tuple[Optional[list[str]], list[Any]]:
    if isinstance(obj, dict) and ("rows" in obj or "data" in obj):
        raw_rows = obj.get("rows", obj.get("data"))
        variables = obj.get("variables") or obj.get("columns")
        return (list(variables) if variables else None), list(raw_rows)
    if isinstance(obj, list):
        return None, list(obj)
    raise ValueError("JSON input must be a list of rows or an object with 'rows'")


def read_json(
    path: str | Path,
    *,
    variables: Optional[Sequence[str]] = None,
    missing_values: Sequence[float] = (),
) -> tuple[list[str], list[list[Any]]]:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    declared, raw_rows = _rows_from_json_object(obj)
    names_in = list(variables) if variables is not None else declared
    names_out, rows = _normalize_records(raw_rows, names_in, missing_values)
    return names_out, rows


def read_jsonl(
    path: str | Path,
    *,
    variables: Optional[Sequence[str]] = None,
    missing_values: Sequence[float] = (),
) -> tuple[list[str], list[list[Any]]]:
    raw_rows: list[Any] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            raw_rows.append(json.loads(line))
    names_in = list(variables) if variables is not None else None
    names_out, rows = _normalize_records(raw_rows, names_in, missing_values)
    return names_out, rows


def _normalize_records(
    raw_rows: Sequence[Any],
    names: Optional[list[str]],
    missing_values: Sequence[float],
) -> tuple[list[str], list[list[Any]]]:
    rows: list[list[Any]] = []
    for record in raw_rows:
        if isinstance(record, dict):
            if names is None:
                names = [str(key) for key in record.keys()]
            rows.append([
                parse_cell(record.get(name), missing_values) for name in names
            ])
        elif isinstance(record, (list, tuple)):
            rows.append([parse_cell(cell, missing_values) for cell in record])
        else:
            raise ValueError(f"unsupported row record: {record!r}")
    if names is None:
        width = max((len(row) for row in rows), default=0)
        names = [f"v{i}" for i in range(width)]
    return names, rows


def read_table(
    path: str | Path,
    *,
    fmt: str = "auto",
    variables: Optional[Sequence[str]] = None,
    missing_values: Sequence[float] = (),
    has_header: bool = True,
) -> tuple[list[str], list[list[Any]]]:
    """Dispatch by extension (or explicit ``fmt``): csv / json / jsonl."""
    path = Path(path)
    chosen = fmt.lower()
    if chosen == "auto":
        suffix = path.suffix.lower()
        chosen = {".csv": "csv", ".tsv": "csv", ".json": "json", ".jsonl": "jsonl"}.get(
            suffix, "csv"
        )
    if chosen in ("csv", "tsv"):
        return read_csv(
            path, has_header=has_header, variables=variables,
            missing_values=missing_values,
            delimiter="\t" if chosen == "tsv" or path.suffix.lower() == ".tsv" else ",",
        )
    if chosen == "json":
        return read_json(path, variables=variables, missing_values=missing_values)
    if chosen == "jsonl":
        return read_jsonl(path, variables=variables, missing_values=missing_values)
    raise ValueError(f"unknown format {fmt!r}; expected csv, json or jsonl")
