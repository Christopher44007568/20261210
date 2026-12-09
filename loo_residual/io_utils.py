"""JSON/CSV loading helpers for the command-line interface."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .parsing import ID_KEYS, WEIGHT_KEYS


def load_json_file(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_csv_file(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = reader.fieldnames or []
        lowered = {header.lower(): header for header in headers}
        id_column = next((lowered[key] for key in ID_KEYS if key in lowered), None)
        weight_column = next(
            (lowered[key] for key in WEIGHT_KEYS if key in lowered), None
        )
        excluded = {column for column in (id_column, weight_column) if column}
        feature_names = [header for header in headers if header not in excluded]
        rows = [dict(row) for row in reader]
    return feature_names, rows


def load_table(path: str | Path) -> tuple[Any, list[str] | None]:
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        feature_names, rows = load_csv_file(path)
        return rows, feature_names
    if suffix in {".json", ".jsonl", ".ndjson"}:
        if suffix == ".jsonl" or suffix == ".ndjson":
            rows = []
            with Path(path).open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line:
                        rows.append(json.loads(line))
            return rows, None
        return load_json_file(path), None
    raise ValueError(f"unsupported input extension: {suffix}")


def write_json_file(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=True)
        handle.write("\n")
