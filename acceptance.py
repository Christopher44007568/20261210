#!/usr/bin/env python3
from __future__ import annotations

import array
import json
import platform
import random
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))

from frequent_candidates import FrequentCandidateSummary  # noqa: E402

LIBRARY = ROOT / "build" / "libfrequent_candidates.so"
BENCH_BIN = ROOT / "build" / "freq_bench"
REPORT_PATH = ARTIFACTS / "acceptance_report.json"


class AcceptanceReport:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.metrics: dict[str, object] = {}
        self.started = time.perf_counter()

    def check(self, name: str, passed: bool, detail: object = "") -> bool:
        entry = {
            "name": name,
            "passed": bool(passed),
            "detail": str(detail)[:1200],
        }
        self.checks.append(entry)
        print(f"[{'PASS' if passed else 'FAIL'}] {name}")
        if detail:
            print(f"       {str(detail)[:500]}")
        return bool(passed)

    @property
    def passed(self) -> bool:
        return all(entry["passed"] for entry in self.checks)

    def write(self) -> None:
        report = {
            "tool": "frequent_candidates.acceptance",
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "elapsed_seconds": round(time.perf_counter() - self.started, 3),
            "tolerance": {
                "frequency_error_fraction": 0.01,
                "throughput_updates_per_second": 10_000_000,
                "state_ratio_of_active_cardinality": 0.02,
            },
            "metrics": self.metrics,
            "checks": self.checks,
            "passed": self.passed,
        }
        temporary = REPORT_PATH.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(REPORT_PATH)


def run_command(command: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def lcg_array(count: int, domain: int, seed: int) -> array.array:
    mask = (1 << 64) - 1
    state = seed
    keys = array.array("Q")
    append = keys.append
    for _ in range(count):
        state = (state * 6364136223846793005 + 1442695040888963407) & mask
        append(state % domain)
    return keys


def check_build(report: AcceptanceReport) -> bool:
    result = run_command(["bash", "build.sh"], timeout=300)
    build_ok = result.returncode == 0 and LIBRARY.exists() and BENCH_BIN.exists()
    return report.check(
        "native build",
        build_ok,
        result.stderr[-800:] if not build_ok else f"{LIBRARY.relative_to(ROOT)}, {BENCH_BIN.relative_to(ROOT)}",
    )


def check_unit_tests(report: AcceptanceReport) -> bool:
    result = run_command(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        timeout=300,
    )
    output = result.stdout + result.stderr
    tail = "\n".join(output.splitlines()[-12:])
    return report.check("unittest suite", result.returncode == 0, tail)


def check_basic_contract(report: AcceptanceReport) -> bool:
    ok = True
    summary = FrequentCandidateSummary(candidate_slots=32)
    ok &= report.check("empty stream", summary.total_updates == 0 and summary.candidates() == [])

    keys = [1] * 20 + [2] * 12 + [3] * 4 + list(range(10, 25))
    exact = Counter(keys)
    summary.update_many(keys)
    ok &= report.check(
        "small cardinality exact counts",
        summary.counts() == dict(exact),
        summary.counts(),
    )

    summary.reset()
    ok &= report.check(
        "reset clears state",
        summary.total_updates == 0 and summary.candidate_count == 0 and summary.candidates() == [],
    )
    summary.close()

    try:
        FrequentCandidateSummary(candidate_slots=0).close()
        ok &= report.check("zero capacity rejected", False)
    except ValueError:
        ok &= report.check("zero capacity rejected", True)

    bytes_summary = FrequentCandidateSummary(candidate_slots=16, key_kind="bytes")
    bytes_summary.update_many(["alpha", "alpha", "café", b"alpha"])
    counts = bytes_summary.counts()
    ok &= report.check(
        "utf8 and bytes object identity",
        counts.get(b"alpha") == 3 and counts.get("café".encode()) == 1,
        counts,
    )
    bytes_summary.close()
    return ok


def check_ten_million_shard_merge(report: AcceptanceReport) -> bool:
    shard_count = 8
    shard_updates = 1_250_000
    total_updates = shard_count * shard_updates
    domain = 1_000_000
    slots = 512
    threshold = total_updates // 100

    special_ids = [10_000_000 + index for index in range(10)]
    special_totals = [
        100_000, 100_001, 120_000, 150_000, 180_000,
        220_000, 260_000, 300_000, 350_000, 400_000,
    ]
    burst_id = 9_000_000_007
    burst_total = 500_000
    required = set(special_ids)
    required.add(burst_id)

    shards: list[FrequentCandidateSummary] = []
    exact: Counter[int] = Counter()
    generation_started = time.perf_counter()

    for shard_index in range(shard_count):
        keys = array.array("Q")
        special_allocated = 0
        for special_id, total_count in zip(special_ids, special_totals):
            share = total_count // shard_count + (1 if shard_index < total_count % shard_count else 0)
            if share:
                keys.extend(array.array("Q", [special_id]) * share)
                special_allocated += share

        burst_share = burst_total // shard_count + (
            1 if shard_index < burst_total % shard_count else 0
        )
        keys.extend(array.array("Q", [burst_id]) * burst_share)
        special_allocated += burst_share

        noise_count = shard_updates - special_allocated
        keys.extend(lcg_array(noise_count, domain, 20261210 + shard_index))
        if len(keys) != shard_updates:
            raise AssertionError((shard_index, len(keys), shard_updates))

        exact.update(keys)
        summary = FrequentCandidateSummary(candidate_slots=slots, key_kind="uint64")
        summary.update_many(keys)
        shards.append(summary)
        del keys

    generation_seconds = time.perf_counter() - generation_started
    merge_started = time.perf_counter()
    merged = FrequentCandidateSummary.merge_shards(shards, candidate_slots=slots, key_kind="uint64")
    merge_seconds = time.perf_counter() - merge_started
    counts = merged.counts()

    missing = required - set(counts)
    allowed_error = total_updates // 100
    errors = {
        key: abs(count - exact[key])
        for key, count in counts.items()
        if abs(count - exact[key]) > allowed_error
    }
    duplicate_candidate_keys = len(counts) != len(merged.candidates())
    report.metrics["scale"] = {
        "updates": total_updates,
        "shards": shard_count,
        "slots": slots,
        "threshold": threshold,
        "generated_seconds": round(generation_seconds, 3),
        "merge_seconds": round(merge_seconds, 3),
        "merged_candidates": merged.candidate_count,
        "state_entry_ratio": slots / domain,
        "max_observed_error": max(
            (abs(count - exact[key]) for key, count in counts.items()), default=0
        ),
    }

    ok = True
    ok &= report.check(
        "10M shard merge: every >=1% threshold object retained",
        not missing,
        f"missing={sorted(missing)[:10]}",
    )
    ok &= report.check(
        "10M shard merge: frequency error <=1% of updates",
        not errors,
        f"violations={list(errors.items())[:5]}; allowed={allowed_error}",
    )
    ok &= report.check(
        "10M shard merge: one candidate per object",
        not duplicate_candidate_keys and merged.candidate_count <= slots,
        f"candidates={merged.candidate_count}",
    )
    report_check = {candidate.key for candidate in merged.report_threshold(threshold)}
    ok &= report.check(
        "10M shard merge: threshold report includes all required objects",
        required.issubset(report_check),
        f"missing_from_report={sorted(required - report_check)[:10]}",
    )

    for shard in shards:
        shard.close()
    merged.close()
    return ok


def check_reset_and_duplicate_merge(report: AcceptanceReport) -> bool:
    rng = random.Random(77123)
    ok = True
    summary = FrequentCandidateSummary(candidate_slots=256, key_kind="uint64")
    epoch_one = [1] * 60_000 + [rng.randrange(50_000) for _ in range(140_000)]
    exact_one = Counter(epoch_one)
    summary.update_many(epoch_one)
    old_seen = 1 in summary.counts()

    summary.reset()
    ok &= report.check(
        "reset removes first epoch candidates and total",
        summary.total_updates == 0 and summary.candidate_count == 0 and not summary.counts(),
        f"old_hot_was_retained={old_seen}",
    )

    epoch_two = [2] * 70_000 + [100_000 + rng.randrange(50_000) for _ in range(130_000)]
    exact_two = Counter(epoch_two)
    summary.update_many(epoch_two)
    counts_two = summary.counts()
    ok &= report.check(
        "reset second epoch has no old object",
        1 not in counts_two and 2 in counts_two,
        {"old_present": 1 in counts_two, "new_count": counts_two.get(2)},
    )
    ok &= report.check(
        "reset second epoch error within 1%",
        abs(counts_two[2] - exact_two[2]) <= 20_000,
        f"reported={counts_two[2]} exact={exact_two[2]}",
    )
    summary.close()

    first = FrequentCandidateSummary(candidate_slots=64)
    first.update_many([42] * 1_000)
    second = FrequentCandidateSummary(candidate_slots=64)
    second.update_many([42] * 2_000 + [43] * 10)
    merged = FrequentCandidateSummary.merge_shards([first, second], candidate_slots=64)
    ok &= report.check(
        "same object across shards summed once in identity",
        merged.counts() == {42: 3_000, 43: 10},
        merged.counts(),
    )
    first.close()
    second.close()
    merged.close()
    return ok


def check_memory(report: AcceptanceReport) -> bool:
    result = run_command(
        [sys.executable, "bench/memory_check.py", "--output", str(ARTIFACTS / "memory_report.json")],
        timeout=300,
    )
    path = ARTIFACTS / "memory_report.json"
    if result.returncode != 0 or not path.exists():
        return report.check("memory ratio gate", False, result.stderr[-800:])
    memory = json.loads(path.read_text(encoding="utf-8"))
    report.metrics["memory"] = memory
    return report.check(
        "state <=2% of active cardinality and bounded",
        memory["passed_ratio"] and memory["state_bytes_estimate"] < 1_000_000,
        {
            "ratio": memory["state_entry_ratio"],
            "native_bytes": memory["state_bytes_estimate"],
            "peak_rss_kb": memory["peak_rss_kb"],
        },
    )


def check_throughput(report: AcceptanceReport) -> bool:
    py_result = run_command(
        [
            sys.executable, "bench/benchmark.py",
            "--n", "10000000", "--slots", "512", "--domain", "1000000",
            "--rounds", "3", "--output", str(ARTIFACTS / "benchmark_report.json"),
        ],
        timeout=300,
    )
    benchmark_path = ARTIFACTS / "benchmark_report.json"
    py_report = {}
    if benchmark_path.exists():
        py_report = json.loads(benchmark_path.read_text(encoding="utf-8"))
    py_rate = py_report.get("median_rate_per_second", 0)
    py_ok = py_result.returncode == 0 and py_rate >= 10_000_000
    report.metrics["python_throughput"] = py_report
    py_check = report.check(
        "Python/ctypes throughput >=10M updates/s",
        py_ok,
        f"median={py_rate:.0f}/s rates={py_report.get('rates_per_second')}",
    )

    cpp_result = run_command([
        str(BENCH_BIN), "--n", "10000000", "--slots", "512",
        "--domain", "1000000", "--rounds", "5", "--json",
    ], timeout=300)
    cpp_report = {}
    for line in cpp_result.stdout.splitlines():
        if line.startswith("{"):
            cpp_report = json.loads(line)
            break
    cpp_rate = cpp_report.get("median_rate", 0)
    cpp_ok = cpp_result.returncode == 0 and cpp_rate >= 10_000_000
    report.metrics["cpp_throughput"] = cpp_report
    cpp_check = report.check(
        "C++ core throughput >=10M updates/s",
        cpp_ok,
        f"median={cpp_rate:.0f}/s rates={cpp_report.get('rates')} stderr={cpp_result.stderr[-200:]}",
    )
    return py_check and cpp_check


def main() -> int:
    report = AcceptanceReport()
    checks = [
        check_build(report),
        check_unit_tests(report),
        check_basic_contract(report),
        check_ten_million_shard_merge(report),
        check_reset_and_duplicate_merge(report),
        check_memory(report),
        check_throughput(report),
    ]
    report.write()
    print(f"\nAcceptance report: {REPORT_PATH}")
    print(f"Checks: {sum(entry['passed'] for entry in report.checks)}/{len(report.checks)} passed")
    return 0 if report.passed and all(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
