#!/usr/bin/env python3
"""Unit tests for the mhf exact BH filter and its C++ CLI.

The Python Fraction oracle is tested against hand-computed BH cases; the CLI
is then compared against the oracle on exact-boundary, shard-permutation,
duplicate and missing-value scenarios.
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import mhf_reference as ref  # noqa: E402

CLI = ROOT / "build" / "mhf"


def ensure_cli() -> Path:
    if not CLI.exists():
        subprocess.run(["make", "build"], cwd=ROOT, check=True)
    return CLI


def write_shard(path: Path, rows: list[tuple[str, str]], header: str = "id,p\n") -> Path:
    path.write_text(header + "".join(f"{pid},{p}\n" for pid, p in rows), encoding="utf-8")
    return path


def run_cli(shard_paths: list[Path], q: str = "0.05", threads: int | None = None,
            extra: list[str] | None = None, out_dir: Path | None = None) -> dict:
    ensure_cli()
    out = out_dir or Path(tempfile.mkdtemp(prefix="mhf-test-"))
    cmd = [str(CLI), "filter", "-q", q, "--out-dir", str(out)]
    if threads is not None:
        cmd += ["--threads", str(threads)]
    if extra:
        cmd += extra
    cmd += [str(p) for p in shard_paths]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"CLI failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    with (out / "ranks.csv").open(encoding="utf-8") as fh:
        ranks = list(csv.DictReader(fh))
    with (out / "discoveries.csv").open(encoding="utf-8") as fh:
        discoveries = list(csv.DictReader(fh))
    with (out / "quarantine.csv").open(encoding="utf-8") as fh:
        quarantine = list(csv.DictReader(fh))
    return {"summary": summary, "ranks": ranks, "discoveries": discoveries,
            "quarantine": quarantine, "out": out}


def assert_cli_matches_oracle(testcase: unittest.TestCase, result: dict, oracle: dict):
    s = result["summary"]
    testcase.assertEqual(s["bh"]["m"], oracle["m"], "m mismatch")
    testcase.assertEqual(s["bh"]["k"], oracle["k"], "k mismatch")
    cpp_disc = {d["id"] for d in result["discoveries"]}
    testcase.assertEqual(cpp_disc, oracle["discovery_set"], "discovery set mismatch")
    rank_by_id = {r["id"]: int(r["rank"]) for r in result["ranks"]}
    testcase.assertEqual(rank_by_id, oracle["rank_of"], "per-id rank mismatch")
    for r in result["ranks"]:
        mid = float(r["midrank"])
        testcase.assertAlmostEqual(mid, oracle["midrank_of"][r["id"]], places=6)
        testcase.assertEqual(r["discovered"] == "true", r["id"] in oracle["discovery_set"])
    if oracle["boundary"]:
        b = s["bh"]["boundary"]
        testcase.assertEqual(Fraction(b["p_exact"]), oracle["boundary"]["p"])
        testcase.assertEqual(Fraction(b["critical_fraction"]), oracle["boundary"]["critical"])
    else:
        testcase.assertIsNone(s["bh"]["boundary"])
    testcase.assertEqual(len(result["quarantine"]), len(oracle["quarantine"]))


class OracleHandCases(unittest.TestCase):
    def run_ref(self, rows, q="0.05"):
        return ref.reference_filter([[(pid, p, i + 1) for i, (pid, p) in enumerate(rows)]], q)

    def test_all_discovered(self):
        rows = [(f"H{i}", "0.001") for i in range(4)]
        r = self.run_ref(rows, "0.05")
        self.assertEqual((r["m"], r["k"]), (4, 4))
        self.assertEqual(set(r["discoveries"]), {f"H{i}" for i in range(4)})

    def test_none_discovered(self):
        rows = [("A", "0.9"), ("B", "0.95"), ("C", "0.99")]
        r = self.run_ref(rows, "0.05")
        self.assertEqual(r["k"], 0)
        self.assertEqual(r["discoveries"], [])
        self.assertIsNone(r["boundary"])

    def test_classic_partial(self):
        rows = [("H1", "0.01"), ("H2", "0.02"), ("H3", "0.03"), ("H4", "0.5")]
        r = self.run_ref(rows, "0.05")
        self.assertEqual(r["k"], 3)
        self.assertEqual(r["discoveries"], ["H1", "H2", "H3"])
        self.assertEqual(r["boundary"]["p"], Fraction("0.03"))

    def test_non_monotone_predicate_includes_late_tie_group(self):
        # m=10, q=0.05 -> thresholds i*0.005.  Five ties at 0.001 (ranks
        # 1..5), then five ties at 0.04 (ranks 6..10): predicate is false at
        # ranks 6,7 and true again at 8 (equality) ... 10; max k = 10.
        rows = [(f"a{i}", "0.001") for i in range(5)] + \
               [(f"b{i}", "0.04") for i in range(5)]
        r = self.run_ref(rows, "0.05")
        self.assertEqual(r["k"], 10)
        self.assertEqual(len(r["discoveries"]), 10)
        self.assertEqual(r["boundary"]["p"], Fraction("0.04"))

    def test_exact_equality_boundary_is_rejected_or_accepted_by_leq(self):
        # m=4, q=0.1 -> critical at rank 2 is exactly 0.05.  p_(2)=0.05 must
        # be discovered (<=, no rounding).
        rows = [("A", "0.01"), ("B", "0.05"), ("C", "0.2"), ("D", "0.9")]
        r = self.run_ref(rows, "0.1")
        self.assertEqual(r["k"], 2)
        self.assertIn("B", r["discovery_set"])

    def test_tiny_values_exact_order(self):
        rows = [("tiny", "1e-300"), ("zeroish", "5e-324"), ("normal", "1e-10")]
        r = self.run_ref(rows, "0.05")
        ordered = sorted(rows, key=lambda rp: ref.parse_exact_decimal(rp[1]))
        self.assertEqual([pid for pid, _ in ordered], ["zeroish", "tiny", "normal"])
        self.assertEqual(r["rank_of"]["zeroish"], 1)
        self.assertEqual(r["rank_of"]["tiny"], 2)
        self.assertEqual(r["rank_of"]["normal"], 3)

    def test_dedup_and_missing(self):
        rows = [
            ("H1", "0.01"), ("H1", "0.01"), ("H2", "NA"),
            ("H3", "NaN"), ("H4", "0.02"), ("H4", "0.020"),
        ]
        r = self.run_ref(rows, "0.05")
        self.assertEqual(r["m"], 2)  # H1 and H4; H2/H3 quarantined
        self.assertEqual(r["duplicate_rows"], 2)  # H1 repeat + H4 repeat
        self.assertEqual(r["category_counts"]["missing"], 1)
        self.assertEqual(r["category_counts"]["nonfinite"], 1)
        self.assertEqual(r["k"], 2)


class CliEndToEnd(unittest.TestCase):
    def setUp(self):
        ensure_cli()
        self.tmp = Path(tempfile.mkdtemp(prefix="mhf-cli-"))

    def test_csv_shard_permutations_and_threads_match_oracle(self):
        rows = [
            ("H0001", "1e-300"), ("H0002", "0.001"), ("H0003", "0.01"),
            ("H0004", "0.02"), ("H0005", "0.03"), ("H0006", "0.04"),
            ("H0007", "0.05"), ("H0008", "0.5"), ("H0009", "NA"),
            ("H0010", "NaN"), ("H0011", "garbage"), ("H0012", "1.5"),
        ]
        shard_a = write_shard(self.tmp / "a.csv", rows[:6])
        shard_b = write_shard(self.tmp / "b.csv", rows[6:])
        oracle = ref.load_batch([shard_a, shard_b], "0.05")
        for order, threads in [
            ([shard_a, shard_b], 1),
            ([shard_b, shard_a], 1),
            ([shard_a, shard_b], 4),
            ([shard_b, shard_a], 8),
        ]:
            out = Path(tempfile.mkdtemp(prefix="mhf-out-"))
            result = run_cli(order, "0.05", threads=threads, out_dir=out)
            assert_cli_matches_oracle(self, result, oracle)
            fps = {result["summary"]["fingerprint"]}
            self.assertEqual(len(fps), 1)
        # Fingerprint is invariant across shard orders/thread counts.
        fp1 = run_cli([shard_a, shard_b], out_dir=Path(tempfile.mkdtemp()))["summary"]["fingerprint"]
        fp2 = run_cli([shard_b, shard_a], threads=1,
                      out_dir=Path(tempfile.mkdtemp()))["summary"]["fingerprint"]
        self.assertEqual(fp1, fp2)

    def test_duplicate_amplification_does_not_change_set(self):
        rows = [("H1", "0.001"), ("H2", "0.01"), ("H3", "0.02"), ("H4", "0.9")]
        s1 = write_shard(self.tmp / "d1.csv", rows)
        s2 = write_shard(self.tmp / "d2.csv", rows)  # full overlap
        base = run_cli([s1], q="0.05", out_dir=Path(tempfile.mkdtemp()))
        doubled = run_cli([s1, s2], q="0.05", out_dir=Path(tempfile.mkdtemp()))
        self.assertEqual(base["summary"]["bh"]["k"], doubled["summary"]["bh"]["k"])
        self.assertEqual(
            {d["id"] for d in base["discoveries"]},
            {d["id"] for d in doubled["discoveries"]},
        )
        self.assertEqual(doubled["summary"]["counts"]["duplicate_rows_removed"], len(rows))
        self.assertEqual(doubled["summary"]["counts"]["valid_distinct_hypotheses"], len(rows))

    def test_exact_boundary_near_miss_tokens(self):
        # Craft decimal tokens straddling the exact BH boundary for m=6 q=0.05.
        # thresholds i*0.05/6 = i/120: rank 4 -> 4/120 = 1/30 = 0.03333...
        # Use exact rational tokens via Fraction strings where terminating.
        rows = [
            ("A", "0.001"), ("B", "0.01"), ("C", "0.02"),
            ("D", "0.03333333333333333"),   # just below 1/30 (~0.033333333333333333)
            ("E", "0.04"), ("F", "0.9"),
        ]
        shard = write_shard(self.tmp / "boundary.csv", rows)
        oracle = ref.load_batch([shard], "0.05")
        result = run_cli([shard], "0.05", out_dir=Path(tempfile.mkdtemp()))
        assert_cli_matches_oracle(self, result, oracle)
        self.assertGreaterEqual(oracle["k"], 4)

    def test_tsv_jsonl_and_stdin(self):
        tsv = self.tmp / "x.tsv"
        tsv.write_text("id\tp\nT1\t0.001\nT2\t0.9\n", encoding="utf-8")
        out = run_cli([tsv], out_dir=Path(tempfile.mkdtemp()))
        self.assertEqual(out["summary"]["bh"]["k"], 1)

        jl = self.tmp / "x.jsonl"
        jl.write_text(
            '{"hypothesis_id": "J1", "p_value": 0.0001}\n'
            '{"hypothesis_id": "J2", "p_value": 0.8}\n'
            '{"hypothesis_id": "J3", "p": "NA"}\n',
            encoding="utf-8",
        )
        out = run_cli([jl], out_dir=Path(tempfile.mkdtemp()))
        self.assertEqual(out["summary"]["counts"]["valid_distinct_hypotheses"], 2)
        self.assertEqual(out["summary"]["bh"]["k"], 1)
        self.assertEqual(out["quarantine"][0]["reason"], "missing")

        proc = subprocess.run(
            [str(CLI), "filter", "-q", "0.05"],
            input="id,p\nS1,0.002\nS2,0.7\n", capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["bh"]["k"], 1)
        self.assertEqual(data["discoveries"][0]["id"], "S1")

    def test_bad_q_exits_nonzero(self):
        shard = write_shard(self.tmp / "q.csv", [("A", "0.1")])
        proc = subprocess.run([str(CLI), "filter", "-q", "not-a-budget", str(shard)],
                              capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
