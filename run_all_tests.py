#!/usr/bin/env python3
"""Run formatting, Rust tests, Clippy, acceptance and throughput gate."""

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
                [str(candidate), "--version"],
                capture_output=True,
                text=True,
                timeout=20,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0 and "cargo" in probe.stdout:
            candidate_path = Path(candidate).resolve()
            cargo_bin = candidate_path.parent
            if cargo_bin.name == "bin" and cargo_bin.parent.parent.name == "toolchains":
                env["PATH"] = f"{cargo_bin}{os.pathsep}{env.get('PATH', '')}"
                env.setdefault("RUSTUP_HOME", str(real_home / ".rustup"))
                env.setdefault("CARGO_HOME", str(real_home / ".cargo"))
            return [str(candidate_path)], env
    raise SystemExit("error: cannot find a working cargo/rust toolchain")


def run_step(name: str, command: list[str], env: dict[str, str] | None = None) -> dict:
    print(f"\n== {name} ==", flush=True)
    started = time.time()
    proc = subprocess.run(command, cwd=ROOT, env=env)
    elapsed = round(time.time() - started, 3)
    record = {
        "name": name,
        "command": command,
        "returncode": proc.returncode,
        "elapsed_seconds": elapsed,
    }
    print(f"-- {name}: rc={proc.returncode} in {elapsed}s", flush=True)
    if proc.returncode != 0:
        raise SystemExit(f"step failed: {name}")
    return record


def main() -> int:
    ARTIFACTS.mkdir(exist_ok=True)
    cargo, cargo_env = discover_cargo()
    steps = []

    steps.append(run_step("rustfmt check", [*cargo, "fmt", "--all", "--", "--check"], cargo_env))
    steps.append(run_step("Rust test suite", [*cargo, "test", "--all-targets"], cargo_env))
    steps.append(
        run_step(
            "Python reference unit tests",
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cargo_env,
        )
    )
    steps.append(
        run_step(
            "Clippy gates",
            [*cargo, "clippy", "--all-targets", "--", "-D", "warnings"],
            cargo_env,
        )
    )
    steps.append(
        run_step("Build release targets", [*cargo, "build", "--release", "--all-targets"], cargo_env)
    )
    steps.append(run_step("Independent Python acceptance", [sys.executable, "acceptance.py"], cargo_env))

    updates = os.environ.get("BENCH_UPDATES", "10000000")
    distinct_rows = os.environ.get("BENCH_DISTINCT_ROWS", "512")
    distinct_columns = os.environ.get("BENCH_DISTINCT_COLUMNS", "512")
    rounds = os.environ.get("BENCH_ROUNDS", "3")
    benchmark_report = ARTIFACTS / "benchmark-report.json"
    steps.append(
        run_step(
            "Throughput gate (>=5,000,000 updates/s)",
            [
                str(ROOT / "target" / "release" / "bench_throughput"),
                "--updates",
                updates,
                "--distinct-rows",
                distinct_rows,
                "--distinct-columns",
                distinct_columns,
                "--rounds",
                rounds,
                "--seed",
                "20261210",
                "--workload",
                "mixed",
                "--json",
                str(benchmark_report),
            ],
        )
    )

    benchmark = json.loads(benchmark_report.read_text(encoding="utf-8"))
    if not benchmark.get("passed_gate"):
        raise SystemExit("throughput gate failed")

    report = {
        "status": "pass",
        "steps": steps,
        "benchmark_report": str(benchmark_report.relative_to(ROOT)),
        "median_updates_per_second": benchmark["median_updates_per_second"],
    }
    (ARTIFACTS / "run-all-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("\nALL CHECKS PASSED")
    print(f"median throughput: {benchmark['median_updates_per_second']:.0f} updates/s")
    print(f"report: {ARTIFACTS / 'run-all-report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
