#!/usr/bin/env python3
"""One-command verification for ordered-stream-merge."""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"


def discover_cargo() -> tuple[list[str], dict[str, str]]:
    env = os.environ.copy()
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    candidates: list[str] = []
    if os.environ.get("CARGO"):
        candidates.append(os.environ["CARGO"])
    on_path = shutil.which("cargo")
    if on_path:
        candidates.append(on_path)
    candidates.extend(sorted((real_home / ".rustup" / "toolchains").glob("*/bin/cargo")))

    for candidate in candidates:
        try:
            probe = subprocess.run(
                [candidate, "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0 and "cargo" in probe.stdout:
            cargo_path = Path(candidate).resolve()
            cargo_bin = cargo_path.parent
            if cargo_bin.name == "bin" and cargo_bin.parent.parent.name == "toolchains":
                env["PATH"] = f"{cargo_bin}{os.pathsep}{env.get('PATH', '')}"
                env.setdefault("RUSTUP_HOME", str(real_home / ".rustup"))
                env.setdefault("CARGO_HOME", str(real_home / ".cargo"))
            return [str(cargo_path)], env
    raise SystemExit("error: cannot find a working cargo/rust toolchain")


def run_step(name: str, command: list[str], env: dict[str, str] | None = None) -> dict:
    print(f"\n== {name} ==")
    started = time.time()
    proc = subprocess.run(command, cwd=ROOT, env=env)
    record = {
        "name": name,
        "command": command,
        "returncode": proc.returncode,
        "elapsed_seconds": round(time.time() - started, 3),
    }
    print(f"-- {name}: rc={proc.returncode} in {record['elapsed_seconds']}s")
    if proc.returncode != 0:
        raise SystemExit(f"step failed: {name}")
    return record


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ARTIFACTS.mkdir(exist_ok=True)
    cargo, cargo_env = discover_cargo()
    rounds = os.environ.get("BENCH_ROUNDS", "5")
    steps: list[dict] = []
    gates: dict[str, object] = {}

    steps.append(run_step("rustfmt check", [*cargo, "fmt", "--all", "--", "--check"], cargo_env))
    steps.append(run_step("Rust test suite", [*cargo, "test", "--all-targets"], cargo_env))
    steps.append(
        run_step(
            "Clippy gates",
            [*cargo, "clippy", "--all-targets", "--", "-D", "warnings"],
            cargo_env,
        )
    )
    steps.append(run_step("Build release targets", [*cargo, "build", "--release", "--all-targets"], cargo_env))
    steps.append(run_step("Independent acceptance", [sys.executable, str(ROOT / "acceptance.py")], cargo_env))

    memory_configs = [
        ("runheap", "memory-runheap.json"),
        ("barrier", "memory-barrier.json"),
    ]
    memory_results = []
    for engine, filename in memory_configs:
        report_path = ARTIFACTS / filename
        command = [
            str(ROOT / "target" / "release" / "memory_check"),
            "--engine",
            engine,
            "--sources",
            "100",
            "--block-size",
            "1024",
            "--blocks-per-source",
            "20",
            "--chunk",
            "1024",
            "--json",
            str(report_path),
        ]
        steps.append(run_step(f"Memory gate ({engine})", command, cargo_env))
        report = load_json(report_path)
        if not report.get("passed") or report["memory_ratio"] > 1.2:
            raise SystemExit(f"memory gate failed for {engine}: {report}")
        memory_results.append(
            {
                "engine": engine,
                "memory_ratio": report["memory_ratio"],
                "extra_peak_bytes": report["extra_peak_bytes"],
                "passed": True,
            }
        )
    gates["memory"] = memory_results

    benchmark_configs = [
        (
            "runheap_tie",
            "benchmark-runheap-tie.json",
            ["--engine", "runheap", "--workload", "tie", "--block-size", "256"],
        ),
        (
            "runheap_ranges",
            "benchmark-runheap-ranges.json",
            ["--engine", "runheap", "--workload", "ranges", "--block-size", "1024"],
        ),
    ]
    benchmark_results = []
    for name, filename, workload_args in benchmark_configs:
        report_path = ARTIFACTS / filename
        command = [
            str(ROOT / "target" / "release" / "bench_merge"),
            *workload_args,
            "--sources",
            "100",
            "--items-per-source",
            "20000",
            "--chunk-size",
            "65536",
            "--rounds",
            rounds,
            "--seed",
            "20261210",
            "--json",
            str(report_path),
        ]
        steps.append(run_step(f"Throughput gate ({name})", command, cargo_env))
        report = load_json(report_path)
        comparison = report["comparison"]
        if not comparison.get("speed_passed") or comparison["speedup_median"] < 4.0:
            raise SystemExit(f"throughput gate failed for {name}: speedup={comparison['speedup_median']}")
        if report["baseline"]["checksum"] != report["optimized"]["checksum"]:
            raise SystemExit(f"checksum mismatch for {name}")
        benchmark_results.append(
            {
                "name": name,
                "workload": report["config"]["workload"],
                "block_size": report["config"]["block_size"],
                "baseline_median_ms": report["baseline"]["median_ms"],
                "optimized_median_ms": report["optimized"]["median_ms"],
                "speedup_median": comparison["speedup_median"],
                "optimized_items_per_second": report["optimized"]["throughput_items_per_s"],
                "passed": True,
            }
        )
    gates["throughput"] = benchmark_results

    acceptance_report = load_json(ARTIFACTS / "acceptance-report.json")
    gates["acceptance"] = {
        "status": acceptance_report["status"],
        "passed_count": acceptance_report["passed_count"],
        "check_count": acceptance_report["check_count"],
    }

    report = {
        "status": "pass",
        "steps": steps,
        "gates": gates,
    }
    (ARTIFACTS / "run-all-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("\nALL CHECKS PASSED")
    print(f"report: {ARTIFACTS / 'run-all-report.json'}")
    for item in benchmark_results:
        print(
            f"  {item['name']}: speedup={item['speedup_median']:.2f}x "
            f"({item['optimized_items_per_second'] / 1e6:.1f}M records/s)"
        )
    for item in memory_results:
        print(f"  memory/{item['engine']}: ratio={item['memory_ratio']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
