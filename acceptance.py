#!/usr/bin/env python3
"""End-to-end acceptance gates for paircorr.

Run from the repository root::

    python3 acceptance.py

The script uses only the Python standard library plus the ``paircorr``
package in this repository.  It writes
``artifacts/acceptance_report.json`` and exits non-zero if any hard gate
fails.  Every requirement in the task statement is exercised here with an
independent high-precision reference.
"""

from __future__ import annotations

import json
import math
import os
import platform
import random
import resource
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from paircorr import (  # noqa: E402
    CorrelationAccumulator,
    backend_name,
    run_shards,
)
from paircorr.benchmark import (  # noqa: E402
    THROUGHPUT_GATE_UPDATES_PER_SEC,
    bench_update_loop,
    make_rows,
    memory_sweep,
)
from paircorr.reference import decimal_pair_reference, relative_error  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)

REPORT: dict[str, Any] = {
    "tool": "paircorr.acceptance",
    "started_at_utc": datetime.now(timezone.utc).isoformat(),
    "python": sys.version.split()[0],
    "platform": platform.platform(),
    "backend": backend_name(),
    "checks": [],
}

# Contract tolerances from the task statement.
REL_TOL = 1e-8
ABS_FLOOR = 1e-10
ORDER_TOL = 1e-12
MERGE_TOL = 1e-10


def record(name: str, passed: bool, detail: dict[str, Any]) -> bool:
    entry = {"name": name, "passed": bool(passed), "detail": detail}
    REPORT["checks"].append(entry)
    print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    print("       " + json.dumps(detail, ensure_ascii=False, default=str)[:1200])
    return passed


def run_check(name: str, fn: Callable[[], tuple[bool, dict[str, Any]]]) -> bool:
    started = time.perf_counter()
    try:
        passed, detail = fn()
    except Exception as exc:  # noqa: BLE001 - record every failure
        passed, detail = False, {
            "exception": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=10),
        }
    detail["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    return record(name, passed, detail)


def oracle_matrix(rows, variables, *, missing_values=()):
    """Run the Decimal oracle for every pair; returns per-pair reference."""
    v = len(variables)
    refs = {}
    for i in range(v):
        for j in range(i + 1, v):
            refs[(i, j)] = decimal_pair_reference(rows, i, j, missing_values)
    return refs


def compare_report_to_oracle(report, refs, *, label=""):
    """Compare every pair cell; returns (ok, stats)."""
    v = len(report.variables)
    max_abs = 0.0
    max_rel_meaningful = 0.0
    max_gated_metric = 0.0
    count_errors: list[dict[str, Any]] = []
    status_errors: list[dict[str, Any]] = []
    cell_details = []
    for i in range(v):
        for j in range(i + 1, v):
            ref = refs[(i, j)]
            got_n = int(report.counts[i][j])
            got_status = report.statuses[i][j]
            got_r = report.correlations[i][j]
            if got_n != ref.n:
                count_errors.append({
                    "pair": [report.variables[i], report.variables[j]],
                    "got_n": got_n, "ref_n": ref.n,
                })
            if got_status != ref.status:
                status_errors.append({
                    "pair": [report.variables[i], report.variables[j]],
                    "got_status": got_status, "ref_status": ref.status,
                })
            if ref.correlation is None:
                if got_r is not None:
                    status_errors.append({
                        "pair": [report.variables[i], report.variables[j]],
                        "unexpected_corr": got_r, "status": got_status,
                    })
                continue
            assert got_r is not None
            abs_err = abs(got_r - ref.correlation)
            max_abs = max(max_abs, abs_err)
            if abs(ref.correlation) >= 1e-6:
                max_rel_meaningful = max(
                    max_rel_meaningful, abs_err / abs(ref.correlation)
                )
            gated = abs_err / max(abs(ref.correlation), ABS_FLOOR)
            max_gated_metric = max(max_gated_metric, gated)
            cell_details.append({
                "pair": [report.variables[i], report.variables[j]],
                "n": ref.n,
                "got_r": got_r,
                "ref_r": ref.correlation,
                "abs_err": abs_err,
                "rel_err": (abs_err / abs(ref.correlation)) if ref.correlation != 0 else None,
            })
    ok = not count_errors and not status_errors and max_gated_metric <= REL_TOL
    return ok, {
        "label": label,
        "pairs": len(refs),
        "max_abs_error": max_abs,
        "max_relative_error_where_|r|>=1e-6": max_rel_meaningful,
        "max_gated_metric_(rtol=1e-8,atol=1e-10)": max_gated_metric,
        "count_errors": count_errors[:10],
        "status_errors": status_errors[:10],
        "worst_cells": sorted(cell_details, key=lambda c: c["abs_err"], reverse=True)[:3],
    }


# ---------------------------------------------------------------- checks


def check_hand_computed() -> tuple[bool, dict[str, Any]]:
    rows = [
        [1.0, 2.0, None],
        [2.0, 4.0, 10.0],
        [3.0, 6.0, 20.0],
        [4.0, None, 30.0],
        [5.0, 10.0, 40.0],
    ]
    acc = CorrelationAccumulator(["a", "b", "c"])
    acc.update_batch(rows)
    rep = acc.report()
    expected_counts = {"a": {"a": 5, "b": 4, "c": 4}, "b": {"a": 4, "b": 4, "c": 3}, "c": {"a": 4, "b": 3, "c": 4}}
    problems = []
    for i, name_i in enumerate(rep.variables):
        for j, name_j in enumerate(rep.variables):
            if rep.counts[i][j] != expected_counts[name_i][name_j]:
                problems.append(("count", name_i, name_j, rep.counts[i][j], expected_counts[name_i][name_j]))
    for pair in (("a", "b"), ("a", "c"), ("b", "c")):
        result = rep.pair(*pair)
        if result.status != "ok" or result.correlation != 1.0:
            problems.append(("corr", pair, result.status, result.correlation))
    # Explicit incremental feeding (one update per row) must match batch.
    acc2 = CorrelationAccumulator(["a", "b", "c"])
    for row in rows:
        acc2.update(row)
    rep2 = acc2.report()
    if rep2.to_dict() != rep.to_dict():
        problems.append(("incremental_vs_batch", rep2.to_dict(), rep.to_dict()))
    return not problems, {"problems": problems, "report": rep.to_dict()}


def _random_dataset(seed: int, v: int, n: int, pattern: str):
    rng = random.Random(seed)
    rows: list[list[Any]] = []
    for t in range(n):
        row: list[Any] = []
        common = rng.gauss(0.0, 1.0)
        for i in range(v):
            missing = False
            if pattern == "mcar":
                missing = rng.random() < 0.25
            elif pattern == "block":
                # Variables 2..4 are absent for contiguous row blocks; plus MCAR.
                in_block = (t // 137) % 3 == 1
                missing = (i in (2, 3, 4) and in_block) or rng.random() < 0.08
            elif pattern == "scale":
                missing = rng.random() < 0.15
            elif pattern == "sparse":
                missing = rng.random() < 0.55
            if missing:
                row.append(None)
                continue
            if pattern == "scale":
                regime = t // (n // 3)
                base = (1e12, 1e6, 1.0)[regime % 3]
                spread = (1.0, 1e-3, 0.01)[regime % 3]
                value = base + spread * (common + 0.4 * rng.gauss(0, 1) + 0.2 * i)
            else:
                scale = 10.0 ** rng.choice([0, 0, 1, 2])
                value = scale * (common + 0.5 * rng.gauss(0, 1) + 0.15 * i)
            row.append(value)
        rows.append(row)
    return rows


def check_decimal_oracle() -> tuple[bool, dict[str, Any]]:
    datasets = [
        ("small_mcar", _random_dataset(101, 3, 240, "mcar"), ["x0", "x1", "x2"], ()),
        ("v6_mixed_scale", _random_dataset(202, 6, 900, "mcar"), [f"v{i}" for i in range(6)], ()),
        ("v10_block_missing", _random_dataset(303, 10, 900, "block"), [f"f{i}" for i in range(10)], ()),
        ("adversarial_scale_regimes", _random_dataset(404, 5, 1500, "scale"), [f"s{i}" for i in range(5)], ()),
        ("sparse_half_missing", _random_dataset(505, 7, 700, "sparse"), [f"q{i}" for i in range(7)], ()),
    ]
    all_details = []
    ok_all = True
    for label, rows, names, sentinels in datasets:
        refs = oracle_matrix(rows, names, missing_values=sentinels)
        acc_native = CorrelationAccumulator(names, missing_values=sentinels, backend="native")
        acc_native.update_batch(rows)
        rep_native = acc_native.report()
        ok_n, stats_n = compare_report_to_oracle(rep_native, refs, label=label + "/native")

        acc_py = CorrelationAccumulator(names, missing_values=sentinels, backend="python")
        acc_py.update_batch(rows)
        rep_py = acc_py.report()
        ok_p, stats_p = compare_report_to_oracle(rep_py, refs, label=label + "/python")

        parity_max = 0.0
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a = rep_native.correlations[i][j]
                b = rep_py.correlations[i][j]
                if a is None or b is None:
                    parity_max = max(parity_max, 0.0 if a == b else math.inf)
                else:
                    parity_max = max(parity_max, abs(a - b))
        parity_ok = parity_max <= ORDER_TOL
        dataset_ok = ok_n and ok_p and parity_ok
        ok_all = ok_all and dataset_ok
        all_details.append({
            "dataset": label, "rows": len(rows), "variables": len(names),
            "native": stats_n, "python": stats_p,
            "native_vs_python_max_abs_diff": parity_max,
            "passed": dataset_ok,
        })
    return ok_all, {"datasets": all_details, "tolerances": {"rel": REL_TOL, "abs_floor": ABS_FLOOR}}


def check_pairwise_rule_no_zero_fill() -> tuple[bool, dict[str, Any]]:
    # Deliberate pattern: zeros would look like real observations and shift r.
    rows = [
        [1.0, 10.0], [2.0, 20.0], [3.0, 30.0], [4.0, 40.0],
        [5.0, None], [None, 50.0], [6.0, 60.0], [7.0, 70.0],
    ]
    rep = CorrelationAccumulator(["x", "y"]).update_batch(rows).report()
    ref = decimal_pair_reference(rows, 0, 1)
    # Pairwise valid rows: indices 0,1,2,3,6,7 -> n=6, perfect linear r=1.
    pairwise_ok = rep.counts[0][1] == 6 and rep.correlations[0][1] == 1.0
    # Zero-fill alternative (missing -> 0) must NOT match our result.
    filled = [[r[0] if r[0] is not None else 0.0, r[1] if r[1] is not None else 0.0] for r in rows]
    zero_fill_ref = decimal_pair_reference(filled, 0, 1)
    no_zero_fill = zero_fill_ref.correlation is not None and abs(zero_fill_ref.correlation - 1.0) > 1e-3
    # Missing tokens and numeric sentinels follow the same rule.
    token_rows = [["1", "a"], ["2", "b"], ["3", "NA"], ["4", "d"], ["", "e"], ["5", "f"]]
    # "a"/"b" are non-numeric strings -> expect ValueError from strict parse path;
    # use numeric-token rows instead:
    token_rows = [[1.0, "10"], [2.0, "20"], [3.0, "NA"], [4.0, "40"], [None, "50"], [6.0, "60"]]
    rep_tok = CorrelationAccumulator(["x", "y"]).update_batch(token_rows).report()
    token_ok = rep_tok.counts[0][1] == 4 and rep_tok.statuses[0][1] == "ok"
    sentinel_rows = [[1.0, 10.0], [2.0, -999.0], [3.0, 30.0], [4.0, 40.0]]
    rep_sen = CorrelationAccumulator(["x", "y"], missing_values=[-999]).update_batch(sentinel_rows).report()
    sentinel_ok = rep_sen.counts[0][1] == 3 and rep_sen.correlations[0][1] == 1.0
    ok = pairwise_ok and no_zero_fill and token_ok and sentinel_ok and rep.correlations[0][1] == ref.correlation == 1.0
    return ok, {
        "pairwise_n": rep.counts[0][1], "pairwise_r": rep.correlations[0][1],
        "decimal_ref_n": ref.n, "decimal_ref_r": ref.correlation,
        "zero_fill_would_give_r": zero_fill_ref.correlation,
        "zero_fill_differs": no_zero_fill,
        "token_rule_n": rep_tok.counts[0][1],
        "sentinel_rule_n": rep_sen.counts[0][1],
    }


def check_order_invariance() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(2026)
    names = ["alpha", "beta", "gamma", "delta"]
    rows = [[rng.gauss(0, 2) if rng.random() > 0.18 else None for _ in range(4)] for _ in range(600)]
    base = CorrelationAccumulator(names).update_batch(rows).report()
    problems = []

    # All 24 column permutations, compared by variable name.
    import itertools
    for perm in itertools.permutations(range(4)):
        perm_names = [names[k] for k in perm]
        perm_rows = [[row[k] for k in perm] for row in rows]
        rep = CorrelationAccumulator(perm_names).update_batch(perm_rows).report()
        for i, ni in enumerate(names):
            for nj in names:
                a = base.pair(ni, nj)
                b = rep.pair(ni, nj)
                if a.n != b.n or a.status != b.status:
                    problems.append(("perm-count/status", perm, ni, nj, a.n, b.n))
                ar, br = a.correlation, b.correlation
                if ar is None or br is None:
                    if ar != br:
                        problems.append(("perm-corr-null", perm, ni, nj))
                elif abs(ar - br) > ORDER_TOL:
                    problems.append(("perm-corr", perm, ni, nj, ar, br))

    # Ten independent row arrival orders + reversed order.
    for seed in range(10):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        rep = CorrelationAccumulator(names).update_batch(shuffled).report()
        for i in range(4):
            for j in range(i + 1, 4):
                a = base.pair(names[i], names[j])
                b = rep.pair(names[i], names[j])
                if a.n != b.n or a.status != b.status or abs(a.correlation - b.correlation) > ORDER_TOL:
                    problems.append(("row-order", seed, i, j))
    reversed_rep = CorrelationAccumulator(names).update_batch(list(reversed(rows))).report()
    for i in range(4):
        for j in range(i + 1, 4):
            a = base.pair(names[i], names[j])
            b = reversed_rep.pair(names[i], names[j])
            if abs(a.correlation - b.correlation) > ORDER_TOL:
                problems.append(("reverse-order", i, j))
    return not problems, {"permutations_checked": 24, "row_orders_checked": 11, "problems": problems[:10]}


def check_merge_sharding() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(777)
    v = 7
    names = [f"m{i}" for i in range(v)]
    rows = _random_dataset(777, v, 1400, "mcar")
    full = CorrelationAccumulator(names).update_batch(rows).report()
    details = []
    ok_all = True

    def merge_chunks(chunks, *, reverse=False, via_bytes=False):
        order = list(range(len(chunks)))
        if reverse:
            order.reverse()
        merged = CorrelationAccumulator(names)
        for k in order:
            shard = CorrelationAccumulator(names)
            shard.update_batch(chunks[k])
            if via_bytes:
                blob = shard.to_bytes()
                shard = CorrelationAccumulator.from_bytes(blob, variables=names)
            merged.merge(shard)
        return merged.report()

    schemes = {}
    for k in (2, 4, 8):
        size = math.ceil(len(rows) / k)
        schemes[f"contiguous_k{k}"] = [rows[i * size:(i + 1) * size] for i in range(k)]
    schemes["round_robin_k4"] = [rows[k::4] for k in range(4)]
    schemes["round_robin_k8"] = [rows[k::8] for k in range(8)]
    tiny = 35
    schemes["many_tiny_shards"] = [rows[i::tiny] for i in range(tiny)]

    for label, chunks in schemes.items():
        for reverse in (False, True):
            for via_bytes in (False, True):
                rep = merge_chunks(chunks, reverse=reverse, via_bytes=via_bytes)
                max_corr_diff = 0.0
                n_mismatch = []
                for i in range(v):
                    for j in range(v):
                        if rep.counts[i][j] != full.counts[i][j]:
                            n_mismatch.append((i, j, rep.counts[i][j], full.counts[i][j]))
                for i in range(v):
                    for j in range(i + 1, v):
                        a = full.correlations[i][j]
                        b = rep.correlations[i][j]
                        if a is None or b is None:
                            max_corr_diff = max(max_corr_diff, 0.0 if a == b else math.inf)
                        else:
                            max_corr_diff = max(max_corr_diff, abs(a - b))
                ok = not n_mismatch and max_corr_diff <= MERGE_TOL
                ok_all = ok_all and ok
                details.append({
                    "scheme": label, "reverse": reverse, "via_bytes": via_bytes,
                    "shards": len(chunks), "max_corr_diff_vs_monolithic": max_corr_diff,
                    "n_mismatches": n_mismatch[:5], "passed": ok,
                })
    # Merge result must also match the Decimal oracle directly.
    refs = oracle_matrix(rows, names)
    merged_rep = merge_chunks(schemes["contiguous_k8"])
    ok_oracle, stats = compare_report_to_oracle(merged_rep, refs, label="merged")
    ok_all = ok_all and ok_oracle
    return ok_all, {"schemes": details, "merged_vs_decimal": stats}


def check_multiprocess_workers() -> tuple[bool, dict[str, Any]]:
    names = [f"w{i}" for i in range(6)]
    rows = _random_dataset(888, 6, 1200, "block")
    full = CorrelationAccumulator(names).update_batch(rows).report()
    results = {}
    ok_all = True
    for workers, shards in ((1, 1), (2, 4), (4, 8), (4, 16)):
        rep = run_shards(rows, names, workers=workers, shard_count=shards)
        max_diff = 0.0
        n_bad = 0
        for i in range(6):
            for j in range(6):
                if rep.counts[i][j] != full.counts[i][j]:
                    n_bad += 1
            for j in range(i + 1, 6):
                a = full.correlations[i][j]
                b = rep.correlations[i][j]
                if a is None or b is None:
                    max_diff = max(max_diff, 0.0 if a == b else math.inf)
                else:
                    max_diff = max(max_diff, abs(a - b))
        ok = n_bad == 0 and max_diff <= MERGE_TOL
        ok_all = ok_all and ok
        results[f"workers{workers}_shards{shards}"] = {
            "max_corr_diff": max_diff, "count_mismatches": n_bad,
            "backend": rep.backend, "passed": ok,
        }
    return ok_all, results


def check_zero_variance_statuses() -> tuple[bool, dict[str, Any]]:
    cases = [
        ("insufficient_empty", [], ["a", "b"], "insufficient_samples"),
        ("insufficient_one_pair", [[1.0, 2.0]], ["a", "b"], "insufficient_samples"),
        ("zero_x", [[1.0, 2.0], [1.0, 3.0], [1.0, 4.0], [1.0, 5.0]], ["a", "b"], "zero_variance_x"),
        ("zero_y", [[2.0, 9.0], [3.0, 9.0], [4.0, 9.0]], ["a", "b"], "zero_variance_y"),
        ("zero_both", [[5.0, 7.0], [5.0, 7.0], [5.0, 7.0]], ["a", "b"], "zero_variance_both"),
        ("constant_then_missing", [[1.0, 2.0], [1.0, None], [None, 3.0], [1.0, 4.0]], ["a", "b"], "zero_variance_x"),
    ]
    details = []
    ok_all = True
    for label, rows, names, expected in cases:
        rep = CorrelationAccumulator(names).update_batch(rows).report()
        status = rep.statuses[0][1]
        corr = rep.correlations[0][1]
        json_text = rep.to_json()
        json_ok = "NaN" not in json_text and "Infinity" not in json_text
        parsed = json.loads(json_text)
        null_ok = parsed["correlations"][0][1] is None if status != "ok" else parsed["correlations"][0][1] is not None
        ok = status == expected and corr is None and json_ok and null_ok
        ok_all = ok_all and ok
        details.append({
            "case": label, "expected_status": expected, "got_status": status,
            "correlation": corr, "json_null_safe": json_ok and null_ok, "passed": ok,
        })
    # Diagonal self status is explicit too.
    rep = CorrelationAccumulator(["c"]).update_batch([[1.0], [1.0], [1.0]]).report()
    diag_ok = rep.statuses[0][0] == "zero_variance_x" and rep.correlations[0][0] is None
    ok_all = ok_all and diag_ok
    return ok_all, {"cases": details, "diagonal_constant_status": rep.statuses[0][0], "diagonal_passed": diag_ok}


def check_scale_changes() -> tuple[bool, dict[str, Any]]:
    rng = random.Random(31337)
    base = [[rng.gauss(0.0, 1.0) for _ in range(4)] for _ in range(1200)]
    names = ["u", "v", "w", "z"]
    reference = CorrelationAccumulator(names).update_batch(base).report()
    scales = [1e9, 2.5, 1e-6, 100.0]
    offsets = [1e12, -77.0, 0.0, 3e8]
    transformed = [[scales[i] * row[i] + offsets[i] for i in range(4)] for row in base]
    rep_t = CorrelationAccumulator(names).update_batch(transformed).report()
    max_positive_diff = 0.0
    for i in range(4):
        for j in range(i + 1, 4):
            a = reference.correlations[i][j]
            b = rep_t.correlations[i][j]
            max_positive_diff = max(max_positive_diff, abs(a - b))
    # Transformed data must still match its own Decimal oracle tightly.
    refs = oracle_matrix(transformed, names)
    ok_oracle, stats = compare_report_to_oracle(rep_t, refs, label="affine_transformed")
    # Streaming scale regime change split into segment shards and merged.
    regime_rows = _random_dataset(909, 4, 1800, "scale")
    seg1, seg2, seg3 = regime_rows[:600], regime_rows[600:1200], regime_rows[1200:]
    merged = CorrelationAccumulator(names)
    for seg in (seg1, seg2, seg3):
        shard = CorrelationAccumulator(names)
        shard.update_batch(seg)
        merged.merge(shard)
    rep_m = merged.report()
    refs_r = oracle_matrix(regime_rows, names)
    ok_regime, stats_r = compare_report_to_oracle(rep_m, refs_r, label="scale_regime_merge")
    ok = ok_oracle and ok_regime and max_positive_diff < 1e-7
    return ok, {
        "affine_max_corr_shift_vs_original": max_positive_diff,
        "affine_vs_decimal": stats,
        "regime_merge_vs_decimal": stats_r,
        "shift_gate": 1e-7,
    }


def check_serialization() -> tuple[bool, dict[str, Any]]:
    rows = _random_dataset(4242, 5, 500, "mcar")
    names = ["p", "q", "r", "s", "t"]
    acc = CorrelationAccumulator(names).update_batch(rows)
    blob = acc.to_bytes()
    restored_native = CorrelationAccumulator.from_bytes(blob, variables=names)
    restored_py = CorrelationAccumulator.from_bytes(blob, variables=names, backend="python")
    rep_a = acc.report()
    rep_n = restored_native.report()
    rep_p = restored_py.report()
    max_n = max(abs(rep_a.correlations[i][j] - rep_n.correlations[i][j])
                for i in range(5) for j in range(i + 1, 5))
    max_p = max(abs(rep_a.correlations[i][j] - rep_p.correlations[i][j])
                for i in range(5) for j in range(i + 1, 5))
    # JSON report round trip keeps null statuses.
    text = rep_a.to_json()
    parsed = json.loads(text)
    json_roundtrip_ok = parsed["variables"] == names and len(parsed["counts"]) == 5
    # Empty accumulator bytes are rejected/handled sanely.
    empty = CorrelationAccumulator(n_variables=3)
    empty_blob = empty.to_bytes()
    empty_restored = CorrelationAccumulator.from_bytes(empty_blob, variables=["v0", "v1", "v2"])
    empty_rep = empty_restored.report()
    empty_ok = all(empty_rep.statuses[i][j] == "insufficient_samples"
                   for i in range(3) for j in range(i + 1, 3))
    ok = max_n <= ORDER_TOL and max_p <= ORDER_TOL and json_roundtrip_ok and empty_ok
    return ok, {
        "blob_bytes": len(blob),
        "native_restore_max_diff": max_n,
        "python_restore_max_diff": max_p,
        "json_roundtrip_ok": json_roundtrip_ok,
        "empty_snapshot_ok": empty_ok,
    }


def check_throughput() -> tuple[bool, dict[str, Any]]:
    result = bench_update_loop(8, 100_000, rounds=3, missing_fraction=0.0)
    median_rate = result["median_updates_per_sec"]
    missing = bench_update_loop(8, 100_000, rounds=3, missing_fraction=0.3)
    ok = median_rate >= THROUGHPUT_GATE_UPDATES_PER_SEC
    return ok, {
        "gate": f"median per-row update throughput >= {THROUGHPUT_GATE_UPDATES_PER_SEC:g} updates/s (V=8 dense)",
        "v8_dense": result,
        "v8_missing30": missing,
        "measured_median": median_rate,
        "margin": round(median_rate / THROUGHPUT_GATE_UPDATES_PER_SEC, 2),
    }


def check_memory() -> tuple[bool, dict[str, Any]]:
    sweep = memory_sweep((2, 4, 8, 16, 32, 64, 128, 256))
    ratio_ok = all(item["record_ratio_to_v_squared"] <= 1.2 for item in sweep)
    # State size must not grow with the number of ingested rows.
    small = CorrelationAccumulator(n_variables=16)
    small.update_batch(make_rows(16, 1_000, seed=1))
    large = CorrelationAccumulator(n_variables=16)
    large.update_batch(make_rows(16, 100_000, seed=1))
    independent_of_rows = small.state_bytes_compact() == large.state_bytes_compact()
    # End-to-end subprocess RSS probe at V=200.
    probe = (
        "import json,resource; from paircorr import CorrelationAccumulator; "
        "from paircorr.benchmark import make_rows; "
        "a=CorrelationAccumulator(n_variables=200); "
        "a.update_batch(make_rows(200,1000,seed=3,missing_fraction=0.2)); "
        "rss=[int(x.split()[1]) for x in open('/proc/self/status') if x.startswith('VmRSS:')][0]; "
        "print(json.dumps({'records':a.state_record_count(),'compact_bytes':a.state_bytes_compact(),"
        "'native_bytes':a.state_bytes_native(),'rss_kb':rss,'ru_maxrss_kb':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe], cwd=str(ROOT), capture_output=True, text=True, timeout=120
    )
    if proc.returncode != 0:
        return False, {"sweep": sweep, "probe_error": proc.stderr[-800:]}
    probe_info = json.loads(proc.stdout.strip().splitlines()[-1])
    rss_ok = probe_info["rss_kb"] < 250_000  # 250 MB generous ceiling
    ok = ratio_ok and independent_of_rows and rss_ok
    return ok, {
        "sweep": sweep,
        "record_ratio_gate": "<= 1.2 * V^2 fixed-size pair records",
        "state_bytes_independent_of_row_count": independent_of_rows,
        "v200_subprocess_probe": probe_info,
        "rss_ceiling_kb": 250_000,
    }


def check_cli() -> tuple[bool, dict[str, Any]]:
    import tempfile
    rng = random.Random(1234)
    names = ["cli_a", "cli_b", "cli_c"]
    rows = [[rng.gauss(0, 1) if rng.random() > 0.1 else None for _ in range(3)] for _ in range(400)]
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / "data.csv"
        with csv_path.open("w", encoding="utf-8") as handle:
            handle.write(",".join(names) + "\n")
            for row in rows:
                handle.write(",".join("" if v is None else repr(v) for v in row) + "\n")
        out_path = Path(td) / "report.json"
        proc = subprocess.run(
            [sys.executable, "-m", "paircorr.cli", "matrix", str(csv_path),
             "--out", str(out_path), "--workers", "2", "--pretty"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            return False, {"stderr": proc.stderr[-1200:], "stdout": proc.stdout[-500:]}
        payload = json.loads(out_path.read_text(encoding="utf-8"))
        expected = CorrelationAccumulator(names).update_batch(rows).report().to_dict()
        count_ok = payload["counts"] == expected["counts"]
        status_ok = payload["statuses"] == expected["statuses"]
        corr_max = max(
            abs((payload["correlations"][i][j] or 0.0) - (expected["correlations"][i][j] or 0.0))
            for i in range(3) for j in range(3)
        )
        # JSONL path + stdout pretty path.
        jsonl_path = Path(td) / "data.jsonl"
        with jsonl_path.open("w", encoding="utf-8") as handle:
            for row in rows[:100]:
                handle.write(json.dumps(dict(zip(names, row))) + "\n")
        proc2 = subprocess.run(
            [sys.executable, "-m", "paircorr.cli", "matrix", str(jsonl_path), "--pretty"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        jsonl_ok = proc2.returncode == 0 and json.loads(proc2.stdout)["variables"] == names
        ok = count_ok and status_ok and corr_max <= ORDER_TOL and jsonl_ok
        return ok, {
            "cli_workers2_rc": proc.returncode,
            "counts_match_inprocess": count_ok,
            "statuses_match_inprocess": status_ok,
            "max_corr_diff": corr_max,
            "jsonl_stdout_ok": jsonl_ok,
            "cli_stderr_tail": proc.stderr[-300:],
        }


def main() -> int:
    checks = [
        ("hand_computed_contract", check_hand_computed),
        ("decimal_oracle_accuracy", check_decimal_oracle),
        ("pairwise_deletion_no_zero_fill", check_pairwise_rule_no_zero_fill),
        ("order_invariance", check_order_invariance),
        ("merge_sharding_equivalence", check_merge_sharding),
        ("multiprocess_workers", check_multiprocess_workers),
        ("zero_variance_explicit_status", check_zero_variance_statuses),
        ("scale_changes", check_scale_changes),
        ("snapshot_serialization", check_serialization),
        ("throughput_200k_gate", check_throughput),
        ("memory_V2_bound", check_memory),
        ("cli_end_to_end", check_cli),
    ]
    results = [run_check(name, fn) for name, fn in checks]
    REPORT["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    REPORT["all_passed"] = all(results)
    REPORT["passed_count"] = sum(results)
    REPORT["total_count"] = len(results)
    out = ARTIFACTS / "acceptance_report.json"
    out.write_text(json.dumps(REPORT, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    print(f"\n{REPORT['passed_count']}/{REPORT['total_count']} checks passed; report -> {out}")
    if not REPORT["all_passed"]:
        print("ACCEPTANCE FAILED", file=sys.stderr)
        return 1
    print("ACCEPTANCE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
