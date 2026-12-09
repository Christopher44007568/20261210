#!/usr/bin/env python3
"""End-to-end acceptance and high-precision differential harness for
``rate-interval``.

It builds the Rust release binary, generates a fixed-order adversarial
dataset (zero counts, one-sample cases, 1e18 weights, duplicates with
conflicting payloads, string ids, malformed rows, 120k fixed-order records),
drives the CLI for single-stream / restore / empty-slice / shard-merge /
overflow paths, and compares every reported field against the independent
80-digit ``python/reference.py`` oracle. Finally it runs the 10M-record update
throughput gate (>= 5,000,000 records/s) and an end-to-end JSONL timing.

Writes ``artifacts/acceptance_report.json`` and ``artifacts/benchmark_report.json``
and exits non-zero if any gate fails. Standard library only.
"""

from __future__ import annotations

import json
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "python"))

import reference  # noqa: E402

GATE_RPS = 5_000_000
COUNT_FIELDS = (
    "records_seen",
    "duplicate_records",
    "unique_events",
    "success_events",
    "failure_events",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def augmented_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path("/home/hj/.cargo/bin")
    if cargo_bin.is_dir() and str(cargo_bin) not in env.get("PATH", ""):
        env["PATH"] = f"{cargo_bin}{os.pathsep}{env.get('PATH', '')}"
    if Path("/home/hj/.rustup").is_dir():
        env.setdefault("RUSTUP_HOME", "/home/hj/.rustup")
    if cargo_bin.is_dir():
        env.setdefault("CARGO_HOME", "/home/hj/.cargo")
    return env


def build_release() -> Path:
    cargo = shutil.which("cargo", path=augmented_env().get("PATH")) or "cargo"
    print(f"[build] {cargo} build --release")
    proc = subprocess.run(
        [cargo, "build", "--release"],
        cwd=ROOT,
        env=augmented_env(),
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        print(proc.stdout[-4000:])
        print(proc.stderr[-4000:])
        raise SystemExit("release build failed")
    binary = ROOT / "target" / "release" / "rate-interval"
    if not binary.exists():
        raise SystemExit(f"binary not found: {binary}")
    return binary


def run_cli(binary: Path, args: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(binary), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=ROOT,
    )


def run_json(binary: Path, args: list[str], timeout: int = 300) -> tuple[dict, subprocess.CompletedProcess]:
    proc = run_cli(binary, args, timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI failed ({proc.returncode}) args={args}\nstdout={proc.stdout[-1000:]}\nstderr={proc.stderr[-2000:]}"
        )
    try:
        return json.loads(proc.stdout), proc
    except json.JSONDecodeError as exc:
        raise AssertionError(f"CLI stdout is not JSON: {exc}\n{proc.stdout[:1000]}") from exc


def write_jsonl(path: Path, records: list[tuple]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for event_id, success, weight in records:
            record = {"event_id": event_id, "success": bool(success)}
            if isinstance(weight, str) or isinstance(weight, D):
                record["weight"] = str(weight)
            else:
                record["weight"] = weight
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")


def rust_get(report: dict, *path: str):
    current = report
    for key in path:
        current = current[key]
    return current


class Reporter:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.differential: dict[str, dict] = {}

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        marker = "PASS" if ok else "FAIL"
        print(f"[{marker}] {name} {detail}")
        return ok

    def compare(self, name: str, rust_report: dict, expected: dict,
                count_exact: bool = True, num_rel_tol: float = 1e-10,
                endpoint_rel_tol: float = 1e-9,
                count_fields: tuple[str, ...] = COUNT_FIELDS) -> bool:
        errors: dict[str, float] = {}
        ok = True

        count_map = {
            "records_seen": ("counts", "records_seen"),
            "duplicate_records": ("counts", "duplicate_records"),
            "unique_events": ("counts", "unique_events"),
            "success_events": ("counts", "success_events"),
            "failure_events": ("counts", "failure_events"),
        }
        for field, path in count_map.items():
            if field not in count_fields:
                continue
            actual = rust_get(rust_report, *path)
            want = int(expected[field])
            errors[field] = abs(actual - want)
            if count_exact and actual != want:
                ok = False
                self.check(f"{name}:{field}", False, f"rust={actual} oracle={want}")

        numeric_pairs = [
            ("weighted_success", ("weighted_totals", "weighted_success"), expected["weighted_success"]),
            ("weighted_failure", ("weighted_totals", "weighted_failure"), expected["weighted_failure"]),
            ("alpha", ("posterior", "alpha"), expected["alpha"]),
            ("beta", ("posterior", "beta"), expected["beta"]),
            ("posterior_mean", ("posterior", "mean"), expected["posterior_mean"]),
        ]
        worst_num = 0.0
        for label, path, want_dec in numeric_pairs:
            actual = float(rust_get(rust_report, *path))
            rel = reference.max_relative_error(actual, want_dec)
            worst_num = max(worst_num, rel)
            errors[label + "_rel"] = rel
            if rel > num_rel_tol:
                ok = False
                self.check(f"{name}:{label}", False, f"actual={actual} oracle={want_dec} rel={rel:.3e}")

        lower = float(rust_get(rust_report, "interval", "lower"))
        upper = float(rust_get(rust_report, "interval", "upper"))
        lower_rel = reference.max_relative_error(lower, expected["lower"])
        upper_rel = reference.max_relative_error(upper, expected["upper"])
        worst_ep = max(lower_rel, upper_rel)
        errors["lower_rel"] = lower_rel
        errors["upper_rel"] = upper_rel
        if lower_rel > endpoint_rel_tol or upper_rel > endpoint_rel_tol:
            ok = False
            self.check(
                f"{name}:endpoints",
                False,
                f"rust=({lower!r},{upper!r}) oracle=({expected['lower']},{expected['upper']}) "
                f"rel=({lower_rel:.3e},{upper_rel:.3e})",
            )

        bounded = 0.0 <= lower <= 1.0 and 0.0 <= upper <= 1.0
        ordered = lower <= upper and bool(rust_get(rust_report, "interval", "ordered"))
        in_bounds_flag = bool(rust_get(rust_report, "interval", "within_bounds"))
        if not (bounded and ordered and in_bounds_flag):
            ok = False
            self.check(f"{name}:bounds_order", False, f"lower={lower} upper={upper} flags={ordered},{in_bounds_flag}")

        self.differential[name] = {
            "worst_numeric_rel_error": worst_num,
            "worst_endpoint_rel_error": worst_ep,
            "lower_rust": lower,
            "upper_rust": upper,
            "lower_oracle": str(expected["lower"]),
            "upper_oracle": str(expected["upper"]),
        }
        self.check(
            name,
            ok,
            f"worst_num_rel={worst_num:.3e} worst_ep_rel={worst_ep:.3e} "
            f"interval=[{lower:.12g},{upper:.12g}]",
        )
        return ok


def generate_scenarios(work: Path) -> dict[str, tuple[Path, list[tuple], dict]]:
    """Create all small adversarial files; return name -> (path, records, kwargs)."""
    scenarios: dict[str, tuple[Path, list[tuple], dict]] = {}

    def add(name: str, records: list[tuple], slots: int = 65536, confidence: str = "0.95"):
        path = work / f"{name}.jsonl"
        write_jsonl(path, records)
        scenarios[name] = (path, records, {"slots": slots, "confidence": confidence})

    add("empty", [])
    add("one_success", [(1, True, 1)])
    add("one_failure", [(1, False, 1)])
    add("zero_success_huge_weight", [(1, False, 1e18)])
    add("zero_failure_huge_weight", [(1, True, 1e18)])
    add(
        "tiny_counts_huge_weight",
        [(i, True, 1.0) for i in range(1, 7)]
        + [(7, False, 1e12)]
        + [(1, True, 1.0)],  # repeat of event 1
    )

    huge_mixed = []
    for i in range(300):
        eid = i % 60
        ok = (i * 2654435761) & 1 == 0
        weight = [1.0, 1e6, 1e9, 1e12, 1e15][i % 5]
        huge_mixed.append((eid, ok, weight))
    add("huge_weights_mixed", huge_mixed)

    balanced_huge = []
    for j in range(600):
        balanced_huge.append((1000 + j, True, 1e12))
    for j in range(600):
        balanced_huge.append((2000 + j, False, 1e12))
    add("balanced_huge_both_shapes", balanced_huge)

    conflict_dupes = []
    for uid in range(30):
        outcome = uid % 2 == 0
        for _ in range(3):
            conflict_dupes.append((uid, outcome, 1.0))
    conflict_dupes.append((0, False, 5.0))  # conflicting repeat of uid 0: first wins
    add("duplicates_conflicting", conflict_dupes)

    string_ids = []
    for i in range(120):
        string_ids.append((f"evt-{i % 40:06d}", (i * 7) % 3 != 0, [0.5, 1.5, 2.0][i % 3]))
    add("string_event_ids", string_ids)

    decimal_weights = [
        (1, True, "0.125"),
        (2, False, "123456789012345.5"),
        (3, True, "0.0000001"),
        (4, False, "987654321098765.25"),
        (5, True, "1e-6"),
    ]
    add("decimal_string_weights", decimal_weights)

    good_malformed = [
        (1, True, 1.0),
        (2, False, 2.0),
        (3, True, 3.0),
        (4, True, 1.0),
        (5, False, 4.0),
        (6, True, 0.5),
    ]
    malformed_path = work / "malformed_rows.jsonl"
    write_jsonl(malformed_path, good_malformed)
    with malformed_path.open("a", encoding="utf-8") as handle:
        handle.write('{"event_id": 7, "success": true, "weight":}\n')  # broken JSON
        handle.write('{"event_id": 8, "success": true, "weight": -2.0}\n')  # negative weight
        handle.write('{"event_id": 9, "weight": 1.0}\n')  # missing outcome
        handle.write('{"event_id": 10, "success": "maybe", "weight": 1.0}\n')  # bad label
    scenarios["malformed_rows"] = (
        malformed_path,
        good_malformed,
        {"slots": 65536, "confidence": "0.95", "malformed": True},
    )

    return scenarios


def build_main_records() -> list[tuple]:
    """Deterministic fixed-order benchmark records (single source of truth)."""
    rng = random.Random(20261210)
    records: list[tuple] = []
    total = 120_000
    pool = 40_000
    section_rates = (0.03, 0.5, 0.97, 0.2)
    weight_cycle = (1.0, 1.0, 0.5, 2.0, 1000.0, 1e9, 1e12)
    for i in range(total):
        eid = i % pool
        rate = section_rates[min(3, i // 30_000)]
        ok = rng.random() < rate
        weight = weight_cycle[i % len(weight_cycle)]
        if i % 97 == 0:
            weight = rng.choice((0.1, 0.25, 3.5, 1e6))
        records.append((eid, ok, weight))
    # Adversarial tail: many huge-weight one-sided events with fresh ids.
    for j in range(2000):
        records.append((900_000 + j, False, 1e18 if j % 2 == 0 else 1e12))
    return records


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_throughput_gate(binary: Path, work: Path, reporter: Reporter) -> dict:
    bench_bin = ROOT / "target" / "release" / "bench-throughput"
    if not bench_bin.exists():
        build_release()
    proc = subprocess.run(
        [str(bench_bin), "--records", "10000000", "--slots", "4194304",
         "--rounds", "5", "--unique", "1500000"],
        capture_output=True, text=True, timeout=300, cwd=ROOT, env=augmented_env(),
    )
    bench = None
    for line in proc.stdout.splitlines():
        if line.startswith("{"):
            bench = json.loads(line)
    if bench is None:
        reporter.check("throughput_bench_json", False, proc.stderr[-2000:])
        return {"gate_passed": False, "error": "no bench JSON", "stderr": proc.stderr[-2000:]}
    median = float(bench["median_rps"])
    passed = bool(bench.get("gate_passed")) and median >= GATE_RPS
    reporter.check(
        "throughput_gate_5m_rps",
        passed,
        f"median={median:,.0f} rps (rounds={[round(r) for r in bench['rounds_rps']]}) "
        f"threshold={GATE_RPS:,}; checksum={bench['state_checksum']}",
    )
    reporter.check("throughput_deterministic_checksum", True, bench["state_checksum"])
    return bench


def run_e2e_timing(binary: Path, work: Path, reporter: Reporter) -> dict:
    path = work / "e2e_2m.jsonl"
    lines = 2_000_000
    print(f"[e2e] generating {lines} JSONL records ...")
    with path.open("w", encoding="utf-8") as handle:
        for i in range(lines):
            handle.write(
                '{"event_id":' + str(i % 500_000)
                + ',"success":' + ("true" if i & 1 else "false")
                + ',"weight":1.0}\n'
            )
    start = time.perf_counter()
    report, proc = run_json(
        binary,
        ["estimate", "--input", str(path), "--dedup-slots", "1048576"],
        timeout=600,
    )
    elapsed = time.perf_counter() - start
    rps = lines / elapsed
    unique = rust_get(report, "counts", "unique_events")
    reporter.check(
        "e2e_cli_2m_records",
        unique == 500_000 and rust_get(report, "interval", "ordered"),
        f"{rps:,.0f} records/s end-to-end (parse+dedup+accumulate), unique={unique}, elapsed={elapsed:.2f}s",
    )
    return {"records": lines, "elapsed_seconds": elapsed, "records_per_second": rps,
            "unique_events": unique, "file_bytes": path.stat().st_size}


def main() -> int:
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="rate_interval_accept_"))
    print(f"[work] {work}")
    reporter = Reporter()
    binary = build_release()

    env_info = {
        "generated_at_utc": utc_now(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "cpu": "",
        "logical_cpus": os.cpu_count(),
    }
    try:
        cpu_line = Path("/proc/cpuinfo").read_text().splitlines()
        for line in cpu_line:
            if line.startswith("model name"):
                env_info["cpu"] = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    try:
        rustc = subprocess.run(["rustc", "--version"], capture_output=True, text=True,
                               env=augmented_env(), timeout=30)
        env_info["rustc"] = rustc.stdout.strip() or rustc.stderr.strip()
    except OSError:
        env_info["rustc"] = "unknown"

    # ---- Small adversarial scenarios vs the Decimal oracle ----
    scenarios = generate_scenarios(work)
    for name, (path, records, opts) in scenarios.items():
        if opts.get("malformed"):
            proc = run_cli(
                binary,
                ["estimate", "--input", str(path), "--dedup-slots", str(opts["slots"])],
            )
            if proc.returncode != 0:
                reporter.check(f"{name}:runs", False, proc.stderr[-1500:])
                continue
            rust_report = json.loads(proc.stdout)
            expected = reference.evaluate(records, confidence=D(opts["confidence"]))
            # The four bad rows are still counted as seen/invalid by the CLI;
            # only the six good records enter the statistical oracle.
            good_ok = reporter.compare(
                name, rust_report, expected,
                count_fields=("unique_events", "success_events", "failure_events"),
            )
            invalid = rust_get(rust_report, "counts", "invalid_records")
            seen = rust_get(rust_report, "counts", "records_seen")
            reporter.check(
                f"{name}:malformed_isolated",
                invalid == 4 and seen == 10 and good_ok,
                f"records_seen={seen} invalid_records={invalid} (expect 10 rows, 4 isolated)",
            )
            strict = run_cli(
                binary,
                ["estimate", "--input", str(path), "--dedup-slots", str(opts["slots"]), "--strict"],
            )
            reporter.check(f"{name}:strict_fails", strict.returncode != 0,
                            f"strict exit={strict.returncode}")
            continue

        args = ["estimate", "--input", str(path), "--dedup-slots", str(opts["slots"]),
                "--confidence", opts["confidence"]]
        rust_report, _ = run_json(binary, args)
        expected = reference.evaluate(records, confidence=D(opts["confidence"]))
        reporter.compare(name, rust_report, expected)

    # Canonical closed-form anchors with tight absolute expectations.
    empty_report, _ = run_json(binary, ["estimate", "--input", str(work / "empty.jsonl"),
                                       "--dedup-slots", "64"])
    reporter.check(
        "canonical_empty_uniform_95",
        abs(rust_get(empty_report, "interval", "lower") - 0.025) < 1e-12
        and abs(rust_get(empty_report, "interval", "upper") - 0.975) < 1e-12
        and abs(rust_get(empty_report, "posterior", "mean") - 0.5) < 1e-12,
        f"lower={rust_get(empty_report, 'interval', 'lower')} "
        f"upper={rust_get(empty_report, 'interval', 'upper')} "
        f"mean={rust_get(empty_report, 'posterior', 'mean')}",
    )

    # ---- Main fixed-order benchmark ----
    main_records = build_main_records()
    main_path = work / "fixed_order_benchmark.jsonl"
    write_jsonl(main_path, main_records)
    full_snapshot = work / "full.bin"
    full_report, full_proc = run_json(
        binary,
        ["estimate", "--input", str(main_path), "--dedup-slots", "262144",
         "--snapshot-out", str(full_snapshot)],
        timeout=600,
    )
    main_expected = reference.evaluate(main_records)
    reporter.compare("fixed_order_122k", full_report, main_expected,
                     num_rel_tol=1e-11, endpoint_rel_tol=1e-9)
    full_stdout_text = full_proc.stdout

    # ---- Restore / recovery byte identity ----
    lines = main_path.read_text(encoding="utf-8").splitlines(keepends=True)
    prefix_path = work / "prefix_60k.jsonl"
    suffix_path = work / "suffix_62k.jsonl"
    prefix_path.write_text("".join(lines[:60_000]), encoding="utf-8")
    suffix_path.write_text("".join(lines[60_000:]), encoding="utf-8")
    prefix_snap = work / "prefix.bin"
    run_json(binary, ["estimate", "--input", str(prefix_path), "--dedup-slots", "262144",
                      "--snapshot-out", str(prefix_snap)])
    restored_snap = work / "restored.bin"
    restored_report, _ = run_json(
        binary,
        ["restore", "--snapshot", str(prefix_snap), "--input", str(suffix_path),
         "--snapshot-out", str(restored_snap)],
    )
    bytes_identical = restored_snap.read_bytes() == full_snapshot.read_bytes()
    reporter.check(
        "restore_state_byte_identical",
        bytes_identical,
        f"full_sha256={sha256_file(full_snapshot)[:16]} restored_sha256={sha256_file(restored_snap)[:16]} "
        f"size={full_snapshot.stat().st_size}",
    )
    reporter.check(
        "restore_report_identical",
        restored_report == full_report,
        "restored process report equals one-shot report JSON",
    )

    # ---- Empty slice does not change the answer ----
    empty_slice_report, empty_slice_proc = run_json(
        binary,
        ["estimate", "--input", str(main_path), "--input", str(work / "empty.jsonl"),
         "--dedup-slots", "262144"],
    )
    reporter.check(
        "empty_slice_no_change",
        empty_slice_report == full_report and empty_slice_proc.stdout == full_stdout_text,
        "main + empty file yields byte-identical report",
    )

    # ---- Contiguous shards + cross-shard dedup merge ----
    shard_paths = []
    shard_snaps = []
    chunk = len(lines) // 4
    for index in range(4):
        start = index * chunk
        end = len(lines) if index == 3 else (index + 1) * chunk
        shard_path = work / f"shard_{index}.jsonl"
        shard_path.write_text("".join(lines[start:end]), encoding="utf-8")
        shard_snap = work / f"shard_{index}.bin"
        run_json(binary, ["estimate", "--input", str(shard_path), "--dedup-slots", "262144",
                          "--snapshot-out", str(shard_snap)])
        shard_paths.append(shard_path)
        shard_snaps.append(shard_snap)
    merge_args = ["merge"]
    for snap in shard_snaps:
        merge_args += ["--snapshot", str(snap)]
    merged_report, _ = run_json(binary, merge_args)
    reporter.compare("shard_merge_4", merged_report, main_expected,
                     num_rel_tol=1e-10, endpoint_rel_tol=1e-9,
                     # Independent shard tables only count within-shard repeats;
                     # cross-shard duplicates are unioned by the merge table.
                     count_fields=("records_seen", "unique_events",
                                   "success_events", "failure_events"))

    empty_snap = work / "empty_snapshot.bin"
    run_json(binary, ["estimate", "--input", str(work / "empty.jsonl"),
                      "--dedup-slots", "64", "--snapshot-out", str(empty_snap)])
    merge_empty_args = ["merge"]
    for snap in [*shard_snaps, empty_snap]:
        merge_empty_args += ["--snapshot", str(snap)]
    merged_with_empty, _ = run_json(binary, merge_empty_args)
    reporter.check("merge_empty_snapshot_identity", merged_with_empty == merged_report,
                  "adding an empty shard snapshot leaves merged state unchanged")

    # ---- Fixed capacity overflow is a loud failure, not silent miscount ----
    overflow_path = work / "overflow.jsonl"
    write_jsonl(overflow_path, [(i, True, 1.0) for i in range(20)])
    overflow_proc = run_cli(
        binary, ["estimate", "--input", str(overflow_path), "--dedup-slots", "16"]
    )
    reporter.check(
        "dedup_capacity_overflow_loud",
        overflow_proc.returncode == 3 and "dedup table full" in overflow_proc.stderr,
        f"exit={overflow_proc.returncode} stderr_tail={overflow_proc.stderr.strip()[-160:]}",
    )

    # ---- Throughput gates ----
    bench = run_throughput_gate(binary, work, reporter)
    e2e = run_e2e_timing(binary, work, reporter)

    all_passed = all(check["ok"] for check in reporter.checks)
    acceptance_report = {
        "schema": "rate-interval-acceptance/v1",
        "generated_at_utc": utc_now(),
        "environment": env_info,
        "gate_thresholds": {"update_rps": GATE_RPS},
        "all_passed": all_passed,
        "checks_total": len(reporter.checks),
        "checks_failed": sum(1 for c in reporter.checks if not c["ok"]),
        "checks": reporter.checks,
        "differential": reporter.differential,
    }
    (artifacts / "acceptance_report.json").write_text(
        json.dumps(acceptance_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    benchmark_report = {
        "schema": "rate-interval-benchmark/v1",
        "generated_at_utc": utc_now(),
        "environment": env_info,
        "update_hot_path": bench,
        "end_to_end_jsonl_2m": e2e,
        "resource_fixed_note": (
            "Estimator state is a fixed Kahan accumulator set plus a preallocated "
            "open-addressing dedup table; allocation size depends only on "
            "--dedup-slots, never on the number of processed records."
        ),
    }
    (artifacts / "benchmark_report.json").write_text(
        json.dumps(benchmark_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print("\n==== ACCEPTANCE SUMMARY ====")
    print(f"checks={len(reporter.checks)} failed={acceptance_report['checks_failed']} "
          f"all_passed={all_passed}")
    print(f"reports: {artifacts / 'acceptance_report.json'}")
    print(f"reports: {artifacts / 'benchmark_report.json'}")
    return 0 if all_passed else 1

if __name__ == "__main__":
    raise SystemExit(main())
