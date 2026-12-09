#!/usr/bin/env python3
"""Independent stdlib acceptance checks for rank-correlation.

The Rust CLI is compared against an exact integer-scaled average-rank
reference.  The script also exercises arbitrary shard orders, strict
monotonic transformations, degenerate constant series, empty shards and
missing/invalid coordinates.
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
CLI = ROOT / "target" / "release" / "rankcorr"


def ensure_cli() -> None:
    if CLI.exists():
        return
    cargo = shutil.which("cargo") or "cargo"
    subprocess.run(
        [cargo, "build", "--release", "--bin", "rankcorr"],
        cwd=ROOT,
        check=True,
    )


def run_cli(paths: list[Path]) -> dict:
    proc = subprocess.run(
        [str(CLI), *[str(path) for path in paths]],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=240,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI failed for {[str(p) for p in paths]}:\n"
            f"stdout={proc.stdout}\nstderr={proc.stderr}"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"CLI did not emit JSON: {proc.stdout!r}") from exc


def format_number(value) -> str:
    if isinstance(value, float):
        return repr(value)
    return str(value)


def write_csv(path: Path, rows: list[tuple], header: bool = True) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        if header:
            handle.write("x,y\n")
        for x, y in rows:
            handle.write(f"{format_number(x)},{format_number(y)}\n")


def split_shards(rows: list[tuple], shard_count: int, rng: random.Random):
    if shard_count <= 1 or len(rows) <= shard_count:
        return [[row] for row in rows]
    cuts = sorted(rng.sample(range(1, len(rows)), shard_count - 1))
    bounds = [0, *cuts, len(rows)]
    return [rows[bounds[index] : bounds[index + 1]] for index in range(len(bounds) - 1)]


def write_shard_set(directory: Path, shards: list[list[tuple]], prefix: str) -> list[Path]:
    paths = []
    for index, shard in enumerate(shards):
        path = directory / f"{prefix}-{index:03d}.csv"
        write_csv(path, shard)
        paths.append(path)
    return paths


def rank2_moments(values: list):
    """Return doubled average ranks and exact integer-scaled tie moments."""
    n = len(values)
    order = sorted(range(n), key=lambda index: values[index])
    rank2 = [0] * n
    sum_squares = 0
    tie_numerator = 0
    lower_count = 0
    center = n + 1

    start = 0
    while start < n:
        end = start + 1
        while end < n and values[order[end]] == values[order[start]]:
            end += 1
        tie_size = end - start
        rank2_value = 2 * lower_count + tie_size + 1
        deviation = rank2_value - center
        sum_squares += tie_size * deviation * deviation
        tie_numerator += tie_size**3 - tie_size
        for position in range(start, end):
            rank2[order[position]] = rank2_value
        lower_count += tie_size
        start = end

    return rank2, sum_squares, tie_numerator


def exact_reference(rows: list[tuple]) -> dict:
    n = len(rows)
    x_values = [row[0] for row in rows]
    y_values = [row[1] for row in rows]
    rx, sx, tx = rank2_moments(x_values)
    ry, sy, ty = rank2_moments(y_values)

    cross_product = sum(rx[index] * ry[index] for index in range(n))
    cross_deviation = cross_product - n * (n + 1) ** 2
    rho = (
        cross_deviation / math.sqrt(sx * sy)
        if sx > 0 and sy > 0
        else 0.0
    )
    return {
        "n": n,
        "rho": rho,
        "cross_product": cross_product,
        "cross_deviation": cross_deviation,
        "ss_x": sx,
        "ss_y": sy,
        "tie_x": tx,
        "tie_y": ty,
    }


def check_reference(checks: list[dict], name: str, result: dict, rows: list[tuple]) -> float:
    reference = exact_reference(rows)
    error = abs(result["rho"] - reference["rho"])
    assert result["valid_count"] == reference["n"], (
        f"{name}: valid count {result['valid_count']} != {reference['n']}"
    )
    assert error < 1e-10, f"{name}: rho error {error!r} >= 1e-10"
    exact = result["exact"]
    assert exact["cross_rank2_product"] == reference["cross_product"], name
    assert exact["cross_deviation"] == reference["cross_deviation"], name
    assert exact["rank2_ss_x"] == reference["ss_x"], name
    assert exact["rank2_ss_y"] == reference["ss_y"], name
    assert exact["tie_numerator_x"] == reference["tie_x"], name
    assert exact["tie_numerator_y"] == reference["tie_y"], name
    assert math.isclose(
        result["tie_correction_x"],
        reference["tie_x"] / 12.0,
        rel_tol=1e-12,
        abs_tol=1e-10,
    ), name
    assert math.isclose(
        result["tie_correction_y"],
        reference["tie_y"] / 12.0,
        rel_tol=1e-12,
        abs_tol=1e-10,
    ), name
    checks.append({"name": name, "rho": result["rho"], "reference_rho": reference["rho"], "abs_error": error})
    return error


def generate_main_rows(rng: random.Random) -> list[tuple[int, int]]:
    rows = []
    for index in range(12_000):
        x = rng.randint(-180, 180)
        y = rng.randint(-120, 260)
        if index % 3 == 0:
            x = round(x / 7) * 7
        if index % 4 == 0:
            y = round(y / 5) * 5
        if index % 17 == 0:
            x = x // 11 * 11
            y = y // 13 * 13
        rows.append((x, y))
    return rows


def main() -> int:
    started = time.time()
    ensure_cli()
    checks: list[dict] = []
    rng = random.Random(50_144_0144)

    with tempfile.TemporaryDirectory(prefix="rank-correlation-accept-") as temporary:
        temporary_path = Path(temporary)
        main_rows = generate_main_rows(rng)
        shards = split_shards(main_rows, 19, rng)
        shard_paths = write_shard_set(temporary_path, shards, "main")

        forward = run_cli(shard_paths)
        max_error = check_reference(checks, "main-19-contiguous-shards", forward, main_rows)

        reversed_result = run_cli(list(reversed(shard_paths)))
        assert reversed_result == forward, "reversed shard merge changed JSON result"
        checks.append({"name": "reversed-shard-order-identical", "rho": reversed_result["rho"], "abs_error": 0.0})

        shuffled_paths = list(shard_paths)
        rng.shuffle(shuffled_paths)
        shuffled_result = run_cli(shuffled_paths)
        assert shuffled_result == forward, "shuffled shard merge changed JSON result"
        checks.append({"name": "shuffled-shard-order-identical", "rho": shuffled_result["rho"], "abs_error": 0.0})

        all_path = temporary_path / "all.csv"
        write_csv(all_path, main_rows)
        single_result = run_cli([all_path])
        assert single_result == forward, "single full file differs from merged shards"
        checks.append({"name": "single-full-file-matches-shards", "rho": single_result["rho"], "abs_error": 0.0})

        empty_path = temporary_path / "empty.csv"
        empty_path.write_text("", encoding="utf-8")
        header_only = temporary_path / "header-only.csv"
        header_only.write_text("x,y\n", encoding="utf-8")
        empty_merge = run_cli([*shard_paths, empty_path, header_only])
        assert empty_merge == forward, "empty/header-only shards changed result"
        checks.append({"name": "empty-and-header-shards-neutral", "rho": empty_merge["rho"], "abs_error": 0.0})

        transformations = {
            "affine": (lambda x: 3 * x + 1, lambda y: 5 * y - 2),
            "cubic": (lambda x: x**3, lambda y: y**3),
            "mixed-scales": (lambda x: 2 * x + 17, lambda y: y**3 - 9),
        }
        for transform_name, (transform_x, transform_y) in transformations.items():
            transformed_shards = [
                [(transform_x(x), transform_y(y)) for x, y in shard] for shard in shards
            ]
            transform_directory = temporary_path / transform_name
            transform_directory.mkdir(exist_ok=True)
            transformed_paths = write_shard_set(
                transform_directory,
                transformed_shards,
                transform_name,
            )
            transformed = run_cli(transformed_paths)
            assert transformed["rho_defined"] is True
            assert abs(transformed["rho"] - forward["rho"]) <= 1e-15, transform_name
            assert transformed["exact"] == forward["exact"], transform_name
            assert transformed["valid_count"] == forward["valid_count"], transform_name
            checks.append(
                {
                    "name": f"monotonic-{transform_name}-invariant",
                    "rho": transformed["rho"],
                    "base_rho": forward["rho"],
                    "abs_error": abs(transformed["rho"] - forward["rho"]),
                }
            )

        high_tie_rows = [(rng.randint(0, 63), rng.randint(0, 63)) for _ in range(50_000)]
        high_tie_shards = split_shards(high_tie_rows, 31, rng)
        high_tie_paths = write_shard_set(temporary_path, high_tie_shards, "high-tie")
        high_tie_result = run_cli(high_tie_paths)
        high_error = check_reference(checks, "50k-high-tie-shards", high_tie_result, high_tie_rows)
        max_error = max(max_error, high_error)

        constant_both = temporary_path / "constant-both.csv"
        write_csv(constant_both, [(42, -7) for _ in range(10_000)])
        constant_both_result = run_cli([constant_both])
        assert constant_both_result["status"] == "constant_both"
        assert constant_both_result["rho_defined"] is False
        assert math.isfinite(constant_both_result["rho"]) and constant_both_result["rho"] == 0.0
        assert constant_both_result["exact"]["rank2_ss_x"] == 0
        assert constant_both_result["exact"]["rank2_ss_y"] == 0
        checks.append({"name": "constant-both-finite-deterministic", "status": "constant_both"})

        constant_x = temporary_path / "constant-x.csv"
        write_csv(constant_x, [(1, index) for index in range(500)])
        constant_x_result = run_cli([constant_x])
        assert constant_x_result["status"] == "constant_x"
        assert not constant_x_result["rho_defined"]
        assert math.isfinite(constant_x_result["rho"])
        checks.append({"name": "constant-x-finite-deterministic", "status": "constant_x"})

        constant_y = temporary_path / "constant-y.csv"
        write_csv(constant_y, [(index, 0) for index in range(500)])
        constant_y_result = run_cli([constant_y])
        assert constant_y_result["status"] == "constant_y"
        assert not constant_y_result["rho_defined"]
        assert math.isfinite(constant_y_result["rho"])
        checks.append({"name": "constant-y-finite-deterministic", "status": "constant_y"})

        missing_path = temporary_path / "missing.csv"
        missing_path.write_text(
            "x,y\n"
            "null,2\n"
            "1,\n"
            "2,NA\n"
            "NaN,3\n"
            "4,5\n"
            "5,6\n",
            encoding="utf-8",
        )
        missing_result = run_cli([missing_path])
        assert missing_result["valid_count"] == 2, missing_result
        assert missing_result["missing_count"] == 3, missing_result
        assert missing_result["invalid_count"] == 1, missing_result
        assert missing_result["status"] == "ok"
        checks.append({"name": "missing-and-nan-explicitly-excluded", "counts": [2, 3, 1]})

        json_path = temporary_path / "json-lines.json"
        json_path.write_text('{"x": 1, "y": 2}\n[2,3]\n[3,4]\n', encoding="utf-8")
        json_result = run_cli([json_path])
        assert json_result["valid_count"] == 3
        assert json_result["status"] == "ok"
        checks.append({"name": "json-and-array-input", "valid_count": 3})

    report = {
        "status": "pass",
        "elapsed_seconds": round(time.time() - started, 3),
        "max_reference_rho_error": max_error,
        "tolerance": 1e-10,
        "check_count": len(checks),
        "checks": checks,
    }
    ARTIFACTS.mkdir(exist_ok=True)
    (ARTIFACTS / "acceptance-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"ACCEPTANCE PASS: {len(checks)} checks; max rho error={max_error:.3e}")
    print(f"report: {ARTIFACTS / 'acceptance-report.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ACCEPTANCE FAIL: {exc}", file=sys.stderr)
        raise
