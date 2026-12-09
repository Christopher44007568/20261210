#!/usr/bin/env python3
"""Independent stdlib acceptance checks for the mergeable contingency tester.

The Rust CLI is compared with a direct whole-table integer-count reference.
The reference evaluates every active row/column pair, including zero cells, and
uses the regularized upper gamma tail with math.lgamma.
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import subprocess
import sys
import time
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
CLI = ROOT / "target" / "release" / "contingency-test"


def find_cargo() -> tuple[list[str], dict[str, str]]:
    env = os.environ.copy()
    candidates: list[str] = []
    if os.environ.get("CARGO"):
        candidates.append(os.environ["CARGO"])
    on_path = shutil.which("cargo")
    if on_path:
        candidates.append(on_path)
    candidates.extend(sorted(Path.home().glob(".rustup/toolchains/*/bin/cargo")))

    for candidate in candidates:
        try:
            probe = subprocess.run(
                [str(candidate), "--version"],
                capture_output=True,
                text=True,
                timeout=20,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0 and "cargo" in probe.stdout:
            cargo_path = Path(candidate).resolve()
            cargo_bin = cargo_path.parent
            if cargo_bin.name == "bin" and cargo_bin.parent.parent.name == "toolchains":
                env["PATH"] = f"{cargo_bin}{os.pathsep}{env.get('PATH', '')}"
                env.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
                env.setdefault("CARGO_HOME", str(Path.home() / ".cargo"))
            return [str(cargo_path)], env
    raise RuntimeError("cannot find a working cargo toolchain")


def ensure_cli() -> None:
    if CLI.exists():
        return
    cargo, env = find_cargo()
    subprocess.run(
        [*cargo, "build", "--release", "--bin", "contingency-test"],
        cwd=ROOT,
        check=True,
        env=env,
    )


def run_cli(arguments: list[str], input_text: str = "") -> dict:
    proc = subprocess.run(
        [str(CLI), *arguments],
        input=input_text,
        capture_output=True,
        text=True,
        timeout=300,
        cwd=ROOT,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI failed rc={proc.returncode} args={arguments}\n"
            f"stdout={proc.stdout[:2000]}\nstderr={proc.stderr[:4000]}"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"CLI emitted non-JSON: {proc.stdout[:1000]!r}") from exc


def gamma_lower_series(a: float, x: float) -> float:
    epsilon = 1e-15
    ap = a
    term = 1.0 / a
    total = term
    for _ in range(1000):
        ap += 1.0
        term *= x / ap
        total += term
        if abs(term) <= abs(total) * epsilon:
            break
    front = math.exp(-x + a * math.log(x) - math.lgamma(a))
    return min(1.0, max(0.0, total * front))


def gamma_upper_cf(a: float, x: float) -> float:
    epsilon = 1e-15
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1e300
    d = 1.0 / b
    fraction = d
    for iteration in range(1, 1001):
        an = -iteration * (iteration - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        fraction *= delta
        if abs(delta - 1.0) <= epsilon and iteration > 10:
            break
    front = math.exp(-x + a * math.log(x) - math.lgamma(a))
    return min(1.0, max(0.0, fraction * front))


def chi2_sf(statistic: float, df: int) -> float:
    if statistic <= 0.0 or df == 0 or not math.isfinite(statistic):
        return 1.0
    a = df / 2.0
    x = statistic / 2.0
    if x < a + 1.0:
        return max(0.0, min(1.0, 1.0 - gamma_lower_series(a, x)))
    return gamma_upper_cf(a, x)


def chi2_critical(alpha: float, df: int) -> float:
    low, high = 0.0, 1.0
    while chi2_sf(high, df) > alpha:
        high *= 2.0
    for _ in range(100):
        middle = (low + high) / 2.0
        if chi2_sf(middle, df) > alpha:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def batch_reference(
    rows: list[tuple[str, str, int]],
    declared_rows: tuple[str, ...] = (),
    declared_columns: tuple[str, ...] = (),
    alpha: float = 0.05,
) -> dict:
    counts: dict[tuple[str, str], int] = defaultdict(int)
    row_margins: dict[str, int] = defaultdict(int)
    column_margins: dict[str, int] = defaultdict(int)
    row_labels = set(declared_rows)
    column_labels = set(declared_columns)

    for row, column, count in rows:
        if count < 0:
            raise ValueError("negative count")
        row_labels.add(row)
        column_labels.add(column)
        if count:
            counts[(row, column)] += count
            row_margins[row] += count
            column_margins[column] += count

    total = sum(counts.values())
    ordered_rows = sorted(row_labels)
    ordered_columns = sorted(column_labels)
    active_rows = sorted(row for row, margin in row_margins.items() if margin > 0)
    active_columns = sorted(column for column, margin in column_margins.items() if margin > 0)

    if total == 0:
        status = "empty"
        chi2 = 0.0
        df = 0
        p_value = 1.0
    elif len(active_rows) == 1 and len(active_columns) == 1:
        status = "single_category"
        chi2 = 0.0
        df = 0
        p_value = 1.0
    elif len(active_rows) < 2 or len(active_columns) < 2:
        status = "degenerate_dimension"
        chi2 = 0.0
        df = 0
        p_value = 1.0
    else:
        status = "ok"
        terms = []
        for row in active_rows:
            row_total = row_margins[row]
            for column in active_columns:
                column_total = column_margins[column]
                count = counts.get((row, column), 0)
                difference = total * count - row_total * column_total
                terms.append(
                    (difference * difference) / (total * row_total * column_total)
                )
        chi2 = math.fsum(terms)
        df = (len(active_rows) - 1) * (len(active_columns) - 1)
        p_value = chi2_sf(chi2, df)

    critical = chi2_critical(alpha, df) if df > 0 else None
    not_tested_conclusion = {
        "empty": "empty_table_not_tested",
        "single_category": "single_category_not_tested",
        "degenerate_dimension": "degenerate_dimension_not_tested",
    }.get(status, f"{status}_not_tested")
    return {
        "status": status,
        "total": total,
        "row_categories": ordered_rows,
        "column_categories": ordered_columns,
        "row_margins": [row_margins.get(row, 0) for row in ordered_rows],
        "column_margins": [column_margins.get(column, 0) for column in ordered_columns],
        "counts": {f"{row}\x1f{column}": count for (row, column), count in sorted(counts.items())},
        "nonzero_cell_count": len(counts),
        "cell_count": len(ordered_rows) * len(ordered_columns),
        "chi2": chi2,
        "p_value": p_value,
        "df": df,
        "critical_value": critical,
        "conclusion": (
            "reject_independence"
            if status == "ok" and p_value <= alpha
            else "do_not_reject_independence"
            if status == "ok"
            else not_tested_conclusion
        ),
    }


def write_long_shard(path: Path, rows: list[tuple[str, str, int]], header: bool = True) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        if header:
            handle.write("row,column,count\n")
        for row, column, count in rows:
            handle.write(f"{row},{column},{count}\n")


def split_shards(rows: list, shard_count: int, rng: random.Random) -> list[list]:
    if shard_count <= 1 or len(rows) <= shard_count:
        return [[row] for row in rows]
    cuts = sorted(rng.sample(range(1, len(rows)), shard_count - 1))
    bounds = [0, *cuts, len(rows)]
    return [rows[bounds[index]:bounds[index + 1]] for index in range(len(bounds) - 1)]


def report_counts(report: dict) -> dict[str, int]:
    return {
        f"{cell['row']}\x1f{cell['column']}": int(cell["count"])
        for cell in report["cells"]
    }


def compare_report(name: str, report: dict, reference: dict, checks: list[dict]) -> float:
    assert report["status"] == reference["status"], (name, report["status"], reference["status"])
    assert report["total"] == reference["total"], name
    assert report["row_categories"] == reference["row_categories"], name
    assert report["column_categories"] == reference["column_categories"], name
    assert [int(value) for value in report["row_margins"]] == reference["row_margins"], name
    assert [int(value) for value in report["column_margins"]] == reference["column_margins"], name
    assert report_counts(report) == reference["counts"], name
    assert int(report["nonzero_cell_count"]) == reference["nonzero_cell_count"], name
    assert int(report["cell_count"]) == reference["cell_count"], name

    chi2_error = abs(float(report["chi2"]) - reference["chi2"])
    p_error = abs(float(report["p_value"]) - reference["p_value"])
    chi2_tolerance = 1e-10 * max(1.0, abs(reference["chi2"]))
    assert chi2_error <= chi2_tolerance, (name, "chi2", report["chi2"], reference["chi2"], chi2_error)
    assert p_error < 1e-10, (name, "p", report["p_value"], reference["p_value"], p_error)
    assert int(report["df"]) == reference["df"], name
    assert report["conclusion"] == reference["conclusion"], (
        name,
        report["conclusion"],
        reference["conclusion"],
        report["p_value"],
        reference["p_value"],
    )
    if reference["critical_value"] is not None:
        critical_error = abs(float(report["critical_value"]) - reference["critical_value"])
        assert critical_error < 1e-10, (name, "critical", critical_error)

    checks.append(
        {
            "name": name,
            "status": report["status"],
            "total": reference["total"],
            "cells": reference["nonzero_cell_count"],
            "chi2": report["chi2"],
            "reference_chi2": reference["chi2"],
            "chi2_abs_error": chi2_error,
            "p_value": report["p_value"],
            "reference_p_value": reference["p_value"],
            "p_abs_error": p_error,
            "conclusion": report["conclusion"],
            "passed": True,
        }
    )
    return p_error


def main() -> int:
    started = time.time()
    ARTIFACTS.mkdir(exist_ok=True)
    ensure_cli()
    rng = random.Random(501_400_140)
    checks: list[dict] = []
    max_p_error = 0.0

    with tempfile.TemporaryDirectory(prefix="contingency-accept-") as temporary:
        temporary_path = Path(temporary)

        main_rows: list[tuple[str, str, int]] = []
        for index in range(16_000):
            row = f"r{rng.randrange(12)}"
            column = f"c{rng.randrange(16)}"
            main_rows.append((row, column, 1))
        main_rows.extend(
            [
                ("rare-row-7", "rare-col-99", 1),
                ("rare-row-8", "c3", 1),
                ("r2", "rare-col-100", 1),
            ]
        )
        declared_rows = ("empty-alpha", "empty-beta")
        declared_columns = ("empty-x", "empty-y")
        shards = split_shards(main_rows, 23, rng)
        shard_paths = []
        for index, shard in enumerate(shards):
            path = temporary_path / f"main-{index:03d}.csv"
            write_long_shard(path, shard)
            shard_paths.append(path)

        base_args = [
            "--alpha",
            "0.05",
            *[value for label in declared_rows for value in ("--declare-row", label)],
            *[value for label in declared_columns for value in ("--declare-column", label)],
        ]
        forward = run_cli([*base_args, *map(str, shard_paths)])
        reference = batch_reference(main_rows, declared_rows, declared_columns)
        max_p_error = max(max_p_error, compare_report("main-23-shuffled-cuts", forward, reference, checks))

        reversed_result = run_cli([*base_args, *map(str, reversed(shard_paths))])
        assert reversed_result == forward, "reversed shard order changed the JSON report"
        checks.append({"name": "reversed-shard-order-identical", "passed": True, "p_abs_error": 0.0})

        shuffled_paths = list(shard_paths)
        rng.shuffle(shuffled_paths)
        shuffled_result = run_cli([*base_args, *map(str, shuffled_paths)])
        assert shuffled_result == forward, "shuffled shard order changed the JSON report"
        checks.append({"name": "shuffled-shard-order-identical", "passed": True, "p_abs_error": 0.0})

        full_path = temporary_path / "main-full.csv"
        write_long_shard(full_path, main_rows)
        full_result = run_cli([*base_args, str(full_path)])
        assert full_result == forward, "one full file differs from merged shards"
        checks.append({"name": "single-full-file-matches-shards", "passed": True, "p_abs_error": 0.0})

        empty_path = temporary_path / "empty.csv"
        empty_path.write_text("", encoding="utf-8")
        header_path = temporary_path / "header-only.csv"
        header_path.write_text("row,column,count\n", encoding="utf-8")
        neutral_result = run_cli(
            [*base_args, *map(str, shard_paths), str(empty_path), str(header_path)]
        )
        assert neutral_result == forward, "empty/header shards changed the report"
        checks.append({"name": "empty-and-header-shards-neutral", "passed": True, "p_abs_error": 0.0})

        known_rows = [
            ("r1", "c1", 10),
            ("r1", "c2", 20),
            ("r2", "c1", 30),
            ("r2", "c2", 40),
        ]
        known_path = temporary_path / "known.csv"
        write_long_shard(known_path, known_rows)
        known_report = run_cli([str(known_path)])
        known_reference = batch_reference(known_rows)
        max_p_error = max(
            max_p_error, compare_report("known-2x2-high-precision", known_report, known_reference, checks)
        )
        assert abs(known_report["p_value"] - math.erfc(math.sqrt(0.7936507936507936 / 2.0))) < 1e-12

        proportional_rows = [
            ("big-r1", "big-c1", 1_000_000_000),
            ("big-r1", "big-c2", 2_000_000_000),
            ("big-r2", "big-c1", 3_000_000_000),
            ("big-r2", "big-c2", 6_000_000_000),
        ]
        proportional_path = temporary_path / "proportional-huge.csv"
        write_long_shard(proportional_path, proportional_rows)
        proportional_report = run_cli([str(proportional_path)])
        assert proportional_report["chi2"] == 0.0, proportional_report
        assert proportional_report["p_value"] == 1.0, proportional_report
        assert proportional_report["total"] == 12_000_000_000
        checks.append(
            {
                "name": "huge-exact-proportional-no-cancellation",
                "passed": True,
                "total": 12_000_000_000,
                "chi2": proportional_report["chi2"],
            }
        )

        wide_one = temporary_path / "wide-one.csv"
        wide_two = temporary_path / "wide-two.csv"
        wide_one.write_text(
            "group,c0,c1,c2\n"
            "empty_group,0,0,0\n"
            "huge_a,1000000000000000000,2000000000000000000,0\n"
            "rare_row,0,0,1\n",
            encoding="utf-8",
        )
        wide_two.write_text(
            "group,c0,c1,c2\n"
            "huge_b,3000000000000000000,0,4000000000000000000\n",
            encoding="utf-8",
        )
        wide_report = run_cli(["--format", "wide", str(wide_one), str(wide_two)])
        wide_rows = [
            ("empty_group", "c0", 0),
            ("empty_group", "c1", 0),
            ("empty_group", "c2", 0),
            ("huge_a", "c0", 10**18),
            ("huge_a", "c1", 2 * 10**18),
            ("rare_row", "c2", 1),
            ("huge_b", "c0", 3 * 10**18),
            ("huge_b", "c2", 4 * 10**18),
        ]
        wide_reference = batch_reference(wide_rows, declared_rows=("empty_group",))
        max_p_error = max(
            max_p_error, compare_report("wide-sparse-huge-merge", wide_report, wide_reference, checks)
        )

        edge_cases = [
            ("empty-stdin", [], "", "empty"),
            ("header-only", [], "row,column,count\n", "empty"),
            ("declared-only", ["--declare-row", "ghost", "--declare-column", "ghost-col"], "", "empty"),
            ("single-cell", [], "a,x\n", "single_category"),
            ("single-cell-count", [], "a,x,42\n", "single_category"),
            ("one-row", [], "g,a\ng,b\n", "degenerate_dimension"),
            ("one-column", [], "a,cat\nb,cat\n", "degenerate_dimension"),
        ]
        for name, arguments, input_text, expected_status in edge_cases:
            report = run_cli(arguments, input_text=input_text)
            assert report["status"] == expected_status, (name, report["status"])
            assert report["p_value"] == 1.0, name
            assert report["df"] == 0, name
            assert report["conclusion"].endswith("_not_tested"), name
            checks.append({"name": f"edge-{name}", "passed": True, "status": expected_status})

        all_empty_wide = temporary_path / "all-empty-wide.csv"
        all_empty_wide.write_text("row,c1,c2\nempty,0,0\n", encoding="utf-8")
        report = run_cli(["--format", "wide", str(all_empty_wide)])
        assert report["status"] == "empty"
        assert report["row_categories"] == ["empty"]
        assert report["column_categories"] == ["c1", "c2"]
        assert report["row_margins"] == [0]
        assert report["column_margins"] == [0, 0]
        checks.append({"name": "edge-all-empty-wide-preserves-categories", "passed": True})

    report_path = ARTIFACTS / "acceptance-report.json"
    report = {
        "status": "pass",
        "elapsed_seconds": round(time.time() - started, 3),
        "check_count": len(checks),
        "max_p_value_abs_error": max_p_error,
        "tolerance": 1e-10,
        "checks": checks,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"ACCEPTANCE PASSED: {len(checks)} checks; max p error={max_p_error:.3e}")
    print(f"report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
