"""CSV / JSONL 事件表读取，产出规范元组流。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterator, Optional

from .records import dict_row_to_tuple, resolve_dict_fields


def iter_csv_tuples(path: str | Path, overrides: Optional[dict] = None,
                    encoding: str = "utf-8-sig") -> Iterator[tuple]:
    with open(path, "r", encoding=encoding, newline="") as handle:
        reader = csv.DictReader(handle)
        fields = None
        for row in reader:
            if fields is None:
                fields = resolve_dict_fields(row, overrides)
            yield dict_row_to_tuple(row, fields)


def iter_jsonl_tuples(path: str | Path, overrides: Optional[dict] = None,
                      encoding: str = "utf-8") -> Iterator[tuple]:
    with open(path, "r", encoding=encoding) as handle:
        fields = None
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number} 不是合法 JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} 的 JSON 行必须是对象")
            if fields is None:
                fields = resolve_dict_fields(row, overrides)
            yield dict_row_to_tuple(row, fields)


def detect_format(path: str | Path, fmt: str = "auto") -> str:
    if fmt != "auto":
        return fmt
    suffix = Path(str(path)).suffix.lower()
    if suffix in (".jsonl", ".ndjson"):
        return "jsonl"
    if suffix == ".json":
        return "json"
    return "csv"


def iter_table_tuples(path: str | Path, fmt: str = "auto",
                      overrides: Optional[dict] = None) -> Iterator[tuple]:
    resolved = detect_format(path, fmt)
    if resolved == "csv":
        yield from iter_csv_tuples(path, overrides)
    elif resolved == "jsonl":
        yield from iter_jsonl_tuples(path, overrides)
    elif resolved == "json":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            data = data["records"]
        if not isinstance(data, list):
            raise ValueError("JSON 输入必须是记录数组或 {'records': [...]}")
        fields = None
        for row in data:
            if fields is None:
                fields = resolve_dict_fields(row, overrides)
            yield dict_row_to_tuple(row, fields)
    else:
        raise ValueError(f"不支持的格式: {fmt}")
