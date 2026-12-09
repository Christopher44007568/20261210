#!/usr/bin/env python3
"""Independent acceptance gates for the mhf multiple-hypothesis filter.

This script is the project's own acceptance harness.  It:

  1. builds the zero-dependency C++17 CLI;
  2. generates a deterministic adversarial batch (tiny p-values, exact
     boundary tokens, duplicates across shards, missing/non-finite/range
     violations, shuffled shards) and compares the CLI against the exact
     Fraction oracle in mhf_reference.py across shard orders, thread counts
     and duplicate amplification;
  3. runs hand-crafted exact-boundary micro batches;
  4. enforces the 5,000,000 records/s throughput gate on 10M rows;
  5. checks peak RSS grows linearly with the hypothesis count and is
     insensitive to the number of shards.

Writes artifacts/acceptance_report.json and artifacts/benchmark_report.json.
Exits non-zero if any hard gate fails.
"""

from __future__ import annotations

import csv
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ART = ROOT / "artifacts"
ART.mkdir(exist_ok=True)
CLI = ROOT / "build" / "mhf"
RATE_GATE = 5_000_000.0

sys.path.insert(0, str(ROOT))
import mhf_reference as ref  # noqa: E402


class Report:
    def __init__(self):
        self.checks: list[dict] = []

    def check(self, name: str, ok: bool, detail=""):
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:800]})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {('- ' + str(detail)[:160]) if detail else ''}")
        return ok

    @property
    def passed(self) -> bool:
        return all(c["ok"] for c in self.checks)


def build_cli(rep: Report):
    proc = subprocess.run(["make", "build"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    ok = proc.returncode == 0 and CLI.exists()
    rep.check("build C++17 CLI", ok, proc.stderr[-400:] if not ok else CLI)
    return ok


def run_cli(paths, q="0.05", threads=None, out_dir=None, extra=None, timeout=600):
    out = Path(out_dir or tempfile.mkdtemp(prefix="mhf-acc-out-"))
    out.mkdir(parents=True, exist_ok=True)
    cmd = [str(CLI), "filter", "-q", q, "--out-dir", str(out)]
    if threads is not None:
        cmd += ["--threads", str(threads)]
    if extra:
        cmd += list(extra)
    cmd += [str(p) for p in paths]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    wall = time.perf_counter() - t0
    if proc.returncode != 0:
        raise AssertionError(f"CLI failed {cmd}: {proc.stderr}\n{proc.stdout[:500]}")
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))

    def read_csv(name):
        p = out / name
        if not p.exists():
            return []
        with p.open(encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    return {
        "summary": summary,
        "ranks": read_csv("ranks.csv"),
        "discoveries": read_csv("discoveries.csv"),
        "quarantine": read_csv("quarantine.csv"),
        "out": out,
        "wall": wall,
    }


def norm_reason(reason: str) -> str:
    if reason.startswith("missing"):
        return "missing"
    if reason in ("nonfinite", "nan", "infinity"):
        return "nonfinite"
    if reason.startswith("unparsable") or reason == "bad_exponent":
        return "unparsable"
    if reason == "out_of_range":
        return "out_of_range"
    return "malformed"


def compare_against_oracle(rep: Report, label: str, result: dict, oracle: dict):
    s = result["summary"]
    c = s["counts"]
    ok = True

    def expect(name, cond, detail=""):
        nonlocal ok
        if not rep.check(f"{label}: {name}", cond, detail):
            ok = False

    expect("m matches oracle", c["valid_distinct_hypotheses"] == oracle["m"],
           f"cpp={c['valid_distinct_hypotheses']} oracle={oracle['m']}")
    expect("k matches oracle", s["bh"]["k"] == oracle["k"],
           f"cpp={s['bh']['k']} oracle={oracle['k']}")
    cpp_set = {d["id"] for d in result["discoveries"]}
    expect("discovery member set exact", cpp_set == oracle["discovery_set"],
           f"only_cpp={sorted(cpp_set - oracle['discovery_set'])[:5]} "
           f"missing={sorted(oracle['discovery_set'] - cpp_set)[:5]}")
    rank_map = {r["id"]: int(r["rank"]) for r in result["ranks"]}
    expect("per-hypothesis rank exact", rank_map == oracle["rank_of"],
           f"rank mismatches={sum(1 for k in oracle['rank_of'] if rank_map.get(k) != oracle['rank_of'][k])}")
    mid_ok = all(abs(float(r["midrank"]) - oracle["midrank_of"][r["id"]]) < 1e-9
                 for r in result["ranks"])
    expect("tie midranks match", mid_ok)
    if oracle["boundary"]:
        b = s["bh"]["boundary"]
        from fractions import Fraction
        expect("boundary p exact", Fraction(b["p_exact"]) == oracle["boundary"]["p"],
               f"cpp={b['p_exact']} oracle={oracle['boundary']['p']}")
        expect("boundary critical fraction exact",
               Fraction(b["critical_fraction"]) == oracle["boundary"]["critical"],
               f"cpp={b['critical_fraction']} oracle={oracle['boundary']['critical']}")
    else:
        expect("boundary absent when k=0", s["bh"]["boundary"] is None)

    expect("duplicate count", c["duplicate_rows_removed"] == oracle["duplicate_rows"],
           f"cpp={c['duplicate_rows_removed']} oracle={oracle['duplicate_rows']}")
    for cat, key in [("missing", "missing_rows"), ("nonfinite", "nonfinite_rows"),
                     ("out_of_range", "out_of_range_rows"), ("unparsable", "unparsable_rows")]:
        expect(f"quarantine count {cat}", c[key] == oracle["category_counts"].get(cat, 0),
               f"cpp={c[key]} oracle={oracle['category_counts'].get(cat, 0)}")

    cpp_q = Counter((norm_reason(q["reason"]), q["raw"]) for q in result["quarantine"])
    ora_q = Counter((q["reason"], q["raw"]) for q in oracle["quarantine"])
    expect("quarantine multiset exact", cpp_q == ora_q,
           f"cpp_only={list((cpp_q - ora_q).items())[:3]} ora_only={list((ora_q - cpp_q).items())[:3]}")
    return ok


def write_shard(path: Path, rows: list[tuple[str, str]], header: str = "id,p\n"):
    path.write_text(header + "".join(f"{pid},{raw}\n" for pid, raw in rows), encoding="utf-8")


def build_adversarial(root: Path):
    rng = random.Random(20261210)
    n_unique = 150_000
    unique_rows: list[tuple[str, str]] = []
    for i in range(n_unique):
        pid = f"H{i:08d}"
        kind = rng.random()
        if kind < 0.70:
            raw = f"{rng.random():.17g}"
        elif kind < 0.82:
            exp = rng.randint(1, 300)
            mant = rng.uniform(1.0, 9.999999999)
            raw = f"{mant:.15g}e-{exp}"
        elif kind < 0.92:
            raw = f"{(rng.random() ** 3) * 0.05:.17g}"
        else:
            raw = f"{rng.random() * 0.9 + 0.001:.17g}"
        unique_rows.append((pid, raw))
    # Explicit edge values on dedicated ids.
    edge = [
        ("E0000000", "0"), ("E0000001", "1"), ("E0000002", "0.05"),
        ("E0000003", "5e-324"), ("E0000004", "1e-300"), ("E0000005", "0.0000000000000000001"),
        ("E0000006", "0.025"), ("E0000007", "0.025000000000000001"),
    ]
    unique_rows.extend(edge)

    stream: list[tuple[str, str]] = list(unique_rows)
    # Duplicate deliveries: ~25% of hypotheses are repeated 1-2 extra times.
    for pid, raw in rng.sample(unique_rows, 38_000):
        stream.append((pid, raw))
        if rng.random() < 0.4:
            stream.append((pid, raw))
    # Missing / invalid rows that must be explicitly isolated.
    bad_markers = ["", "NA", "N/A", "null", "none", "NaN", "nan", "inf", "Infinity",
                   "1.5", "-0.2", "not-a-p", "0.1.2", "missing", "NULL"]
    for j in range(1_400):
        marker = bad_markers[j % len(bad_markers)]
        stream.append((f"Q{j:06d}", marker))

    rng.shuffle(stream)
    k_shards = 7
    shards_dir = root / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    chunks = [[] for _ in range(k_shards)]
    for idx, row in enumerate(stream):
        chunks[idx % k_shards].append(row)
    for si, chunk in enumerate(chunks):
        p = shards_dir / f"shard_{si:02d}.csv"
        write_shard(p, chunk)
        paths.append(p)
    return sorted(paths), len(stream), n_unique + len(edge)


def micro_boundary_cases(root: Path):
    """Small exact-boundary batches; oracle defines the expected answer."""
    cases = []
    # m=6, q=0.05: rank-3 threshold = 3/120 = 1/40 = 0.025 exactly.
    cases.append([
        ("A1", "0.001"), ("A2", "0.01"), ("A3", "0.025"),
        ("A4", "0.2"), ("A5", "0.5"), ("A6", "0.9"),
    ])
    # Same but rank-3 token sits 1e-18 above the exact boundary.
    cases.append([
        ("B1", "0.001"), ("B2", "0.01"), ("B3", "0.025000000000000001"),
        ("B4", "0.2"), ("B5", "0.5"), ("B6", "0.9"),
    ])
    # q=1/3 style budget via decimal 0.3333333333333333; m=3.
    cases.append([("C1", "0.0001"), ("C2", "0.1"), ("C3", "0.5")])
    # All tiny ties.
    cases.append([(f"T{i}", "1e-200") for i in range(20)])
    # Mixed exact equalities at several ranks.
    cases.append([
        ("D1", "0.005"), ("D2", "0.01"), ("D3", "0.015"), ("D4", "0.02"),
        ("D5", "0.025"), ("D6", "0.03"), ("D7", "0.035"), ("D8", "0.9"),
    ])
    dirp = root / "micro"
    dirp.mkdir(parents=True, exist_ok=True)
    out = []
    for ci, rows in enumerate(cases):
        p = dirp / f"micro_{ci}.csv"
        write_shard(p, rows)
        q = "0.3333333333333333" if ci == 2 else "0.05"
        out.append((p, q))
    return out


def run_performance_gate(rep: Report):
    cmd = [str(CLI), "bench", "--rows", "10000000", "--shards", "8", "--repeats", "7"]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    wall = time.perf_counter() - t0
    if proc.returncode not in (0, 3):
        rep.check("performance bench runs", False, proc.stderr[-500:])
        return None
    bench = json.loads(proc.stdout)
    median = bench["median_rate_per_sec"]
    ok = median >= RATE_GATE
    rep.check(f"throughput >= {RATE_GATE/1e6:.0f}M records/s (10M rows, median of 7)",
              ok, f"median={median/1e6:.2f}M/s best={max(bench['rates_per_sec'])/1e6:.2f}M/s "
                  f"threads={bench.get('threads')} wall={wall:.1f}s")
    report = {
        "rows": bench["rows"], "shards": bench["shards"], "repeats": bench["repeats"],
        "threads": bench.get("threads"), "seconds": bench["seconds"],
        "rates_per_sec": bench["rates_per_sec"],
        "median_rate_per_sec": median, "best_rate_per_sec": max(bench["rates_per_sec"]),
        "gate_rate_per_sec": RATE_GATE, "pass": ok, "wall_seconds": wall,
    }
    (ART / "benchmark_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def generate_mem_dataset(path: Path, n_rows: int, n_shards: int):
    rng = random.Random(99 + n_rows)
    path.mkdir(parents=True, exist_ok=True)
    chunks = [[] for _ in range(n_shards)]
    for i in range(n_rows):
        p = f"{rng.random():.17g}"
        chunks[i % n_shards].append((f"M{i:09d}", p))
    paths = []
    for si, chunk in enumerate(chunks):
        sp = path / f"mem_{si}.csv"
        write_shard(sp, chunk)
        paths.append(sp)
    return sorted(paths)


def run_cli_rss(paths, q="0.05"):
    out = Path(tempfile.mkdtemp(prefix="mhf-mem-"))
    summary = out / "summary.json"
    stdout_f = open(out / "stdout.json", "wb")
    stderr_f = open(out / "stderr.txt", "wb")
    cmd = [str(CLI), "filter", "-q", q, "--out-dir", str(out), "--no-records",
           "--ranks-csv", "/dev/null", "--discoveries-csv", "/dev/null",
           "--quarantine-csv", "/dev/null", "--summary", str(summary)]
    cmd += [str(p) for p in paths]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=stdout_f, stderr=stderr_f)
    peak_kb = 0
    status = None
    try:
        while True:
            try:
                for line in Path(f"/proc/{proc.pid}/status").read_text().splitlines():
                    if line.startswith("VmHWM:"):
                        peak_kb = max(peak_kb, int(line.split()[1]))
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
            rc = proc.poll()
            if rc is not None:
                status = rc
                break
            time.sleep(0.002)
        proc.wait()
    finally:
        stdout_f.close()
        stderr_f.close()
    if status != 0:
        raise AssertionError(f"memory CLI failed code={status}: "
                             f"{(out / 'stderr.txt').read_text()[:400]}")
    return peak_kb  # KB on Linux (VmHWM high-water mark)


def run_memory_gate(rep: Report):
    root = Path(tempfile.mkdtemp(prefix="mhf-memdata-"))
    p1 = generate_mem_dataset(root / "n1", 1_000_000, 4)
    p4 = generate_mem_dataset(root / "n4", 4_000_000, 4)
    p1_one = generate_mem_dataset(root / "n1_one", 1_000_000, 1)
    p1_eight = generate_mem_dataset(root / "n1_eight", 1_000_000, 8)
    rss_1m = run_cli_rss(p1)
    rss_4m = run_cli_rss(p4)
    rss_1m_1shard = run_cli_rss(p1_one)
    rss_1m_8shard = run_cli_rss(p1_eight)
    linear_ratio = rss_4m / max(1, rss_1m)
    shard_ratio = max(rss_1m_1shard, rss_1m_8shard) / max(1, min(rss_1m_1shard, rss_1m_8shard))
    ok_linear = linear_ratio <= 4.6 and rss_4m < 2_600_000
    ok_shards = shard_ratio <= 1.8
    rep.check("RSS grows linearly with hypothesis count (1M vs 4M)", ok_linear,
              f"rss_1m={rss_1m/1024:.0f}MB rss_4m={rss_4m/1024:.0f}MB ratio={linear_ratio:.2f}")
    rep.check("RSS insensitive to shard count (1 vs 8 at 1M)", ok_shards,
              f"1shard={rss_1m_1shard/1024:.0f}MB 8shard={rss_1m_8shard/1024:.0f}MB ratio={shard_ratio:.2f}")
    return {
        "rss_kb": {"1m_4shards": rss_1m, "4m_4shards": rss_4m,
                   "1m_1shard": rss_1m_1shard, "1m_8shards": rss_1m_8shard},
        "linear_ratio_4x": linear_ratio, "shard_count_ratio": shard_ratio,
        "linear_pass": ok_linear, "shard_pass": ok_shards,
    }


def main():
    rep = Report()
    if not build_cli(rep):
        write_report(rep, None, None)
        return 1

    work = Path(tempfile.mkdtemp(prefix="mhf-accept-"))
    print(f"workdir={work}")

    # --- Adversarial whole-batch comparison across orders/threads ----------
    canonical, total_rows, n_unique = build_adversarial(work)
    print(f"adversarial batch: {total_rows} rows, {n_unique} unique ids, {len(canonical)} shards")
    oracle = ref.load_batch(canonical, "0.05")
    rep.check("oracle processes adversarial batch", oracle["m"] > 100_000,
              f"m={oracle['m']} k={oracle['k']} quarantine={len(oracle['quarantine'])}")

    permutations = [
        ("canonical/threads1", canonical, 1),
        ("canonical/threads16", canonical, 16),
        ("reversed/threads1", list(reversed(canonical)), 1),
        ("random-order/threads8", [canonical[i] for i in
                                    random.Random(7).sample(range(len(canonical)), len(canonical))], 8),
    ]
    fps = set()
    correctness_runs = []
    for label, paths, threads in permutations:
        result = run_cli(paths, "0.05", threads=threads)
        ok = compare_against_oracle(rep, label, result, oracle)
        fps.add(result["summary"]["fingerprint"])
        correctness_runs.append({"label": label, "ok": ok,
                                 "k": result["summary"]["bh"]["k"],
                                 "m": result["summary"]["counts"]["valid_distinct_hypotheses"],
                                 "wall": round(result["wall"], 3)})
    rep.check("fingerprint identical across orders/thread counts", len(fps) == 1, f"fps={fps}")

    # Duplicate amplification: list every shard twice.
    amp_paths = canonical * 2
    oracle_amp = ref.load_batch(amp_paths, "0.05")
    amp_result = run_cli(amp_paths, "0.05", threads=8)
    compare_against_oracle(rep, "duplicate-amplified(2x)", amp_result, oracle_amp)
    rep.check("duplicate amplification keeps discovery count",
              amp_result["summary"]["bh"]["k"] == oracle["k"] and
              amp_result["summary"]["counts"]["valid_distinct_hypotheses"] == oracle["m"],
              f"k={amp_result['summary']['bh']['k']} m={amp_result['summary']['counts']['valid_distinct_hypotheses']}")

    # --- Exact boundary micro batches --------------------------------------
    micro_results = []
    for idx, (path, q) in enumerate(micro_boundary_cases(work)):
        mo = ref.load_batch([path], q)
        mr = run_cli([path], q=q, threads=1)
        ok = compare_against_oracle(rep, f"micro{idx}", mr, mo)
        micro_results.append({"case": idx, "q": q, "oracle_k": mo["k"],
                              "cpp_k": mr["summary"]["bh"]["k"], "ok": ok})
    rep.check("all exact-boundary micro cases match", all(m["ok"] for m in micro_results),
              json.dumps(micro_results, ensure_ascii=False))

    # --- Performance and memory gates -------------------------------------
    perf = run_performance_gate(rep)
    mem = run_memory_gate(rep)

    report = {
        "tool": "mhf", "version": "1.0.0",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "overall_pass": rep.passed,
        "adversarial": {"total_rows": total_rows, "unique_ids": n_unique,
                        "shards": len(canonical), "oracle_m": oracle["m"],
                        "oracle_k": oracle["k"],
                        "oracle_quarantine": len(oracle["quarantine"]),
                        "runs": correctness_runs,
                        "duplicate_amplification_k": amp_result["summary"]["bh"]["k"]},
        "micro_cases": micro_results,
        "performance": perf,
        "memory": mem,
        "checks": rep.checks,
    }
    write_report(rep, report, perf)
    print("\n=== acceptance summary ===")
    print(f"checks: {sum(c['ok'] for c in rep.checks)}/{len(rep.checks)} passed")
    print(f"overall_pass={rep.passed}")
    return 0 if rep.passed else 1


def write_report(rep: Report, report: dict | None, perf):
    if report is None:
        report = {"tool": "mhf", "overall_pass": False, "checks": rep.checks}
    (ART / "acceptance_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {ART / 'acceptance_report.json'}")


if __name__ == "__main__":
    sys.exit(main())
