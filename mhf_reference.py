#!/usr/bin/env python3
"""Independent exact reference for the mhf multiple-hypothesis filter.

This is the stdlib-only oracle used by tests/acceptance.  It implements the
canonical whole-batch Benjamini-Hochberg step-up procedure with exact
``fractions.Fraction`` arithmetic on the raw decimal tokens, so it shares no
code with the C++ engine.  The acceptance harness compares the C++ CLI's
discovery set, boundary, per-hypothesis ranks and quarantine against this
module on adversarial and randomized batches.

Semantics mirrored by the C++ engine:
  * missing / non-finite / out-of-range / unparsable p-values are quarantined;
  * valid rows are deduplicated by hypothesis id (repeated ids count once;
    conflicting p-values resolve to the smallest exact p);
  * m = distinct valid hypotheses; sort by ``(exact p, id)``;
  * k = max { i : p_(i) <= q*i/m } with exact comparison;
  * discoveries are the first k canonical ranks.
"""

from __future__ import annotations

import csv
import json
import re
from fractions import Fraction
from pathlib import Path
from typing import Iterable

MISSING_MARKERS = {
    "", "na", "n/a", "n.a.", "n.a", "null", "none", "nil", "missing",
    "missing_value", "unknown", "?", ".",
}
NONFINITE_MARKERS = {
    "nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity",
    "+infinity", "-infinity",
}
ID_ALIASES = [
    "id", "hypothesis_id", "hypothesis", "hid", "uid", "user_id", "name",
    "key", "feature", "probe", "gene", "variant", "record_id", "row_id",
    "item_id", "hyp", "identifier",
]
P_ALIASES = ["p", "pvalue", "pvalues", "pval", "prob"]

_DECIMAL_RE = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


def parse_exact_decimal(token: str) -> Fraction:
    """Parse a finite decimal/scientific token into an exact Fraction."""
    text = token.strip()
    sign = 1
    if text and text[0] in "+-":
        if text[0] == "-":
            sign = -1
        text = text[1:]
    mantissa, _, exp_part = text.partition("e")
    if not exp_part and ("E" in text):
        mantissa, _, exp_part = text.partition("E")
    if "." in mantissa:
        whole, frac = mantissa.split(".", 1)
    else:
        whole, frac = mantissa, ""
    digits = (whole + frac).lstrip("0") or "0"
    frac_digits = len(frac)
    exponent = int(exp_part) if exp_part else 0
    value = Fraction(int(digits), 1) * Fraction(10) ** (exponent - frac_digits)
    return sign * value


def classify_p(raw: str) -> tuple[str, Fraction | None]:
    """Return (category, exact p).

    category is one of ``number``, ``missing``, ``nonfinite``,
    ``unparsable`` or ``out_of_range``.
    """
    token = (raw or "").strip()
    low = token.lower()
    if low in MISSING_MARKERS:
        return "missing", None
    if low in NONFINITE_MARKERS:
        return "nonfinite", None
    if not _DECIMAL_RE.match(token):
        return "unparsable", None
    value = parse_exact_decimal(token)
    if value < 0 or value > 1:
        return "out_of_range", None
    return "number", value


def _norm_header(name: str) -> str:
    return re.sub(r"[_.\-\s]", "", name.strip().lower())


def _alias_index(header: list[str], aliases: list[str]) -> int:
    normalized = [_norm_header(h) for h in header]
    for alias in aliases:
        if alias in normalized:
            return normalized.index(alias)
    return -1


def load_records(path: str | Path) -> list[tuple[str, str, int]]:
    """Load one shard into ``(id, raw_p_token, physical_line_no)`` records.

    Row-level quarantine classification is left to :func:`reference_filter`;
    structural JSON errors raise.  CSV/TSV headers and aliases are detected
    the same way the C++ CLI does.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    records: list[tuple[str, str, int]] = []

    if suffix in (".jsonl", ".ndjson"):
        with path.open("r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict):
                    pid = _pick_field(obj, ID_ALIASES) or f"row-{path.name}-{line_no}"
                    pval = _pick_field(obj, P_ALIASES)
                    records.append((str(pid), "" if pval is None else str(pval), line_no))
                elif isinstance(obj, list):
                    if len(obj) >= 2:
                        records.append((str(obj[0]), str(obj[1]), line_no))
                    elif len(obj) == 1:
                        records.append((f"row-{path.name}-{line_no}", str(obj[0]), line_no))
        return records

    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("rows", "data", "records", "shards", "items"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
        if not isinstance(data, list):
            raise ValueError(f"JSON shard {path} has no record array")
        for line_no, item in enumerate(data, 1):
            if isinstance(item, dict):
                pid = _pick_field(item, ID_ALIASES) or f"row-{path.name}-{line_no}"
                pval = _pick_field(item, P_ALIASES)
                records.append((str(pid), "" if pval is None else str(pval), line_no))
            elif isinstance(item, list):
                if len(item) >= 2:
                    records.append((str(item[0]), str(item[1]), line_no))
                elif len(item) == 1:
                    records.append((f"row-{path.name}-{line_no}", str(item[0]), line_no))
        return records

    delim = "\t" if suffix == ".tsv" else ","
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter=delim)
        header: list[str] | None = None
        id_idx = -1
        p_idx = -1
        for line_no, row in enumerate(reader, 1):
            if not row or all(not cell.strip() for cell in row):
                continue
            if row[0].lstrip().startswith("#"):
                continue
            if header is None:
                header = [cell.strip() for cell in row]
                auto_p = _alias_index(header, P_ALIASES)
                auto_id = _alias_index(header, ID_ALIASES)
                looks_header = auto_p >= 0 or auto_id >= 0
                if looks_header:
                    p_idx = auto_p if auto_p >= 0 else (1 if len(header) >= 2 else 0)
                    id_idx = auto_id
                    continue
                id_idx = 0 if len(row) >= 2 else -1
                p_idx = 1 if len(row) >= 2 else 0
            if p_idx >= len(row):
                records.append(("", "", line_no))
                continue
            pid = row[id_idx].strip() if id_idx >= 0 and id_idx < len(row) else ""
            if not pid:
                pid = f"row-{path.name}-{line_no}"
            records.append((pid, row[p_idx].strip(), line_no))
    return records


def _pick_field(obj: dict, aliases: list[str]):
    normalized = {_norm_header(k): v for k, v in obj.items()}
    for alias in aliases:
        if alias in normalized:
            value = normalized[alias]
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False)
            return value
    return None


def reference_filter(
    shard_records: Iterable[list[tuple[str, str, int]]],
    q_text: str = "0.05",
) -> dict:
    """Run the exact canonical BH filter over ordered shard record lists.

    ``shard_records`` is an iterable of per-shard record lists in the order
    that defines the whole-batch reference concatenation.
    """
    q = parse_exact_decimal(q_text)
    if not (0 <= q <= 1):
        raise ValueError(f"q out of range: {q_text}")

    quarantine: list[dict] = []
    # id -> {"p": Fraction, "raw": str, "first": order}
    unique: dict[str, dict] = {}
    input_rows = 0
    duplicate_rows = 0
    duplicate_conflicts = 0
    category_counts = {
        "missing": 0, "nonfinite": 0, "out_of_range": 0, "unparsable": 0,
    }
    shard_count = 0

    for shard_index, records in enumerate(shard_records):
        shard_count += 1
        for pid, raw, line_no in records:
            input_rows += 1
            category, value = classify_p(raw)
            if category != "number":
                category_counts[category] = category_counts.get(category, 0) + 1
                quarantine.append({
                    "shard": shard_index, "line": line_no, "id": pid,
                    "raw": raw, "reason": category,
                })
                continue
            if pid in unique:
                duplicate_rows += 1
                old = unique[pid]["p"]
                if value != old:
                    duplicate_conflicts += 1
                    if value < old:
                        unique[pid]["p"] = value
                        unique[pid]["raw"] = raw
            else:
                unique[pid] = {"p": value, "raw": raw}

    ordered_ids = sorted(unique.keys(), key=lambda pid: (unique[pid]["p"], pid))
    m = len(ordered_ids)
    sorted_p = [unique[pid]["p"] for pid in ordered_ids]

    k = 0
    for i in range(m, 0, -1):
        if sorted_p[i - 1] <= q * i / m:
            k = i
            break

    rank_of: dict[str, int] = {}
    midrank_of: dict[str, float] = {}
    tie_groups: list[tuple[int, int]] = []
    i = 0
    while i < m:
        j = i + 1
        while j < m and sorted_p[j] == sorted_p[i]:
            j += 1
        for pos in range(i, j):
            rank_of[ordered_ids[pos]] = pos + 1
            midrank_of[ordered_ids[pos]] = (i + 1 + j) / 2.0
        tie_groups.append((i + 1, j))
        i = j

    boundary = None
    if k > 0:
        boundary_p = sorted_p[k - 1]
        boundary = {
            "rank": k,
            "p": boundary_p,
            "critical": q * k / m,
        }

    discoveries = [pid for pid in ordered_ids[:k]]
    return {
        "q_text": q_text,
        "q": q,
        "input_rows": input_rows,
        "shard_count": shard_count,
        "m": m,
        "k": k,
        "discoveries": discoveries,
        "discovery_set": set(discoveries),
        "rank_of": rank_of,
        "midrank_of": midrank_of,
        "p_of": {pid: unique[pid]["p"] for pid in ordered_ids},
        "boundary": boundary,
        "quarantine": quarantine,
        "category_counts": category_counts,
        "duplicate_rows": duplicate_rows,
        "duplicate_conflicts": duplicate_conflicts,
    }


def _decimal_scale(token: str) -> int:
    """Return the power-of-ten denominator scale used by parse_exact_decimal."""
    text = token.strip().lstrip("+-")
    mantissa, _, exp_part = text.partition("e")
    if not exp_part and "E" in text:
        mantissa, _, exp_part = text.partition("E")
    frac = mantissa.split(".", 1)[1] if "." in mantissa else ""
    exponent = int(exp_part) if exp_part else 0
    return max(0, len(frac) - exponent)


def load_batch(paths: list[str | Path], q_text: str = "0.05") -> dict:
    """Load shard files in the given order and run the reference filter."""
    shards = [[(pid, raw, line) for pid, raw, line in load_records(path)] for path in paths]
    return reference_filter(shards, q_text)


if __name__ == "__main__":  # pragma: no cover - tiny CLI for manual checks
    import argparse

    ap = argparse.ArgumentParser(description="Exact Python reference for mhf")
    ap.add_argument("shards", nargs="+")
    ap.add_argument("-q", "--q", default="0.05")
    args = ap.parse_args()
    result = load_batch(args.shards, args.q)
    print(json.dumps({
        "m": result["m"], "k": result["k"],
        "discoveries": result["discoveries"],
        "boundary_p": str(result["boundary"]["p"]) if result["boundary"] else None,
        "quarantine": len(result["quarantine"]),
    }, ensure_ascii=False, indent=2))
