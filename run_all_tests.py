#!/usr/bin/env python3
"""One-command acceptance entry point for the streaming LZ4 frame library.

The C11 library and tests are the implementation under test.  This script
builds them with make when available (otherwise invokes a C compiler
directly), runs the 1000+ deterministic regression checks, exercises the CLI
under several source chunk sizes, and measures the 500 MB/s / 1.2x memory
gates.  Only the Python standard library is required.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
CLI_DIR = ARTIFACTS / "python-cli"

CORPUS_PAIRS = {
    "corpus/frames/empty-size-bx-crc.lz4": "corpus/raw/empty.bin",
    "corpus/frames/tiny-default.lz4": "corpus/raw/tiny.bin",
    "corpus/frames/det-ind-b4-size-bx.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-link-b4-bx.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-ind-b5-size-crc.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-link-b5-nocrc.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-ind-b6-bx.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-link-b6-size-crc.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-ind-b7-bx.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/det-link-b7-crc.lz4": "corpus/raw/deterministic.bin",
    "corpus/frames/large-ind-b7-bx.lz4":
        "corpus/raw/deterministic-large.bin",
    "corpus/frames/large-link-b7-bx-crc.lz4":
        "corpus/raw/deterministic-large.bin",
    "corpus/frames/skippable-around.lz4":
        "corpus/raw/deterministic.bin",
}

CHUNK_SIZES = (1, 3, 64, 4096)


def run_command(command: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    print("$", " ".join(command), flush=True)
    return subprocess.run(command, cwd=cwd, text=True, capture_output=True)


def require_success(completed: subprocess.CompletedProcess[str], label: str) -> None:
    if completed.returncode != 0:
        print(f"FAILED: {label} (exit {completed.returncode})", file=sys.stderr)
        if completed.stdout:
            print(completed.stdout[-12000:], file=sys.stderr)
        if completed.stderr:
            print(completed.stderr[-12000:], file=sys.stderr)
        raise SystemExit(1)


def build() -> tuple[Path, Path, Path]:
    ARTIFACTS.mkdir(exist_ok=True)
    (ROOT / "build").mkdir(exist_ok=True)
    make = shutil.which("make")
    if make is not None:
        env = os.environ.copy()
        env.setdefault("CC", "cc")
        completed = subprocess.run(
            [make, "-C", str(ROOT), "all"], env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if completed.returncode != 0:
            print(completed.stdout[-20000:], file=sys.stderr)
            raise SystemExit("make all failed")
    else:
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if compiler is None:
            raise SystemExit("No C compiler or make found; install gcc/clang.")
        flags = ["-std=c11", "-O3", "-Wall", "-Wextra", "-Wpedantic",
                 "-Iinclude"]
        commands = [
            [compiler, *flags, "-c", "src/lz4frame.c", "-o",
             "build/lz4frame.o"],
            [compiler, *flags, "src/lz4frame_cli.c", "build/lz4frame.o",
             "-o", "build/lz4frame"],
            [compiler, *flags, "tests/test_lz4frame.c", "build/lz4frame.o",
             "-o", "build/test_lz4frame"],
            [compiler, *flags, "bench/lz4frame_bench.c", "build/lz4frame.o",
             "-o", "build/lz4frame_bench"],
        ]
        for command in commands:
            require_success(run_command(command), "build")

    cli = ROOT / "build" / "lz4frame"
    test_bin = ROOT / "build" / "test_lz4frame"
    bench_bin = ROOT / "build" / "lz4frame_bench"
    for path in (cli, test_bin, bench_bin):
        if not path.is_file() or not os.access(path, os.X_OK):
            raise SystemExit(f"missing executable: {path}")
    return cli, test_bin, bench_bin


def run_unit_tests(test_bin: Path) -> dict:
    report_path = ARTIFACTS / "acceptance-report.json"
    completed = run_command([str(test_bin), "--report", str(report_path)])
    print(completed.stdout)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr)
    if completed.returncode != 0:
        raise SystemExit("C regression tests failed")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not report.get("ok") or report.get("failures") != 0:
        raise SystemExit(f"acceptance report reports failures: {report}")
    return report


def run_cli_chunk_matrix(cli: Path) -> None:
    CLI_DIR.mkdir(parents=True, exist_ok=True)
    for frame_name, raw_name in CORPUS_PAIRS.items():
        frame = ROOT / frame_name
        expected = (ROOT / raw_name).read_bytes()
        for chunk in CHUNK_SIZES:
            output_path = CLI_DIR / (
                frame_name.replace("/", "_") + f".chunk{chunk}.out")
            completed = run_command([
                str(cli), "decode", "--read-chunk", str(chunk),
                str(frame), str(output_path),
            ])
            require_success(completed, f"CLI decode {frame_name} chunk={chunk}")
            actual = output_path.read_bytes()
            if actual != expected:
                raise SystemExit(
                    f"CLI output mismatch for {frame_name} chunk={chunk}: "
                    f"expected {len(expected)} bytes, got {len(actual)}")
    print(f"CLI chunk matrix: {len(CORPUS_PAIRS) * len(CHUNK_SIZES)} "
          "frame/chunk combinations matched")


def run_cli_failure_contract(cli: Path) -> None:
    source = ROOT / "corpus/frames/tiny-default.lz4"
    truncated = CLI_DIR / "tiny-truncated-content-crc.lz4"
    data = source.read_bytes()
    truncated.write_bytes(data[:-4])
    completed = run_command([
        str(cli), "test", "--read-chunk", "7", str(truncated)])
    if completed.returncode == 0:
        raise SystemExit("truncated content-checksum stream was reported as success")
    stderr = completed.stderr + completed.stdout
    if "content checksum" not in stderr and "truncated" not in stderr:
        raise SystemExit(f"unexpected truncation diagnostic: {stderr}")

    corrupted = CLI_DIR / "tiny-corrupt-crc.lz4"
    bad = bytearray(data)
    bad[-1] ^= 0xFF
    corrupted.write_bytes(bad)
    completed = run_command([str(cli), "test", "--json", str(corrupted)])
    if completed.returncode == 0:
        raise SystemExit("corrupted content checksum was reported as success")
    print("CLI failure contract: truncation and checksum corruption exit nonzero")


def run_benchmark(bench_bin: Path, name: str, args: list[str],
                  report_name: str) -> dict:
    report_path = ARTIFACTS / report_name
    command = [str(bench_bin), *args, "--report", str(report_path)]
    completed = run_command(command)
    print(completed.stdout)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr)
    require_success(completed, f"benchmark {name}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not report.get("pass"):
        raise SystemExit(f"benchmark gate failed for {name}: {report}")
    if report["best_mb_per_s"] < 500.0:
        raise SystemExit(f"{name} throughput below 500 MB/s")
    if report["buffer_ratio"] > 1.2:
        raise SystemExit(f"{name} working-set ratio above 1.2")
    return report


def main() -> int:
    cli, test_bin, bench_bin = build()
    unit_report = run_unit_tests(test_bin)
    run_cli_chunk_matrix(cli)
    run_cli_failure_contract(cli)
    throughput = run_benchmark(
        bench_bin, "independent mixed",
        ["--bytes", "67108864", "--iterations", "5"],
        "benchmark-report.json")
    linked_throughput = run_benchmark(
        bench_bin, "linked mixed",
        ["--linked", "--bytes", "33554432", "--iterations", "3"],
        "benchmark-linked-report.json")

    summary = {
        "ok": True,
        "unit_checks": unit_report["checks"],
        "unit_failures": unit_report["failures"],
        "cli_combinations": len(CORPUS_PAIRS) * len(CHUNK_SIZES),
        "independent_best_mb_per_s": throughput["best_mb_per_s"],
        "independent_buffer_ratio": throughput["buffer_ratio"],
        "linked_best_mb_per_s": linked_throughput["best_mb_per_s"],
        "linked_buffer_ratio": linked_throughput["buffer_ratio"],
        "threshold_mb_per_s": 500.0,
        "memory_ratio_limit": 1.2,
    }
    (ARTIFACTS / "run-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    print("\nACCEPTANCE PASS")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
