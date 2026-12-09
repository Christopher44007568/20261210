#!/usr/bin/env python3
"""Build the native engine and run every correctness and performance gate."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def cargo_command() -> list[str]:
    cargo = shutil.which("cargo")
    if cargo:
        return [cargo]
    local_cargo = Path.home() / ".local" / "bin" / "cargo"
    if local_cargo.exists():
        return [str(local_cargo)]
    raise SystemExit("cargo was not found; install Rust or run ./build.sh")


def run(command: list[str], environment: dict[str, str]) -> None:
    print(f"\n$ {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=ROOT, env=environment, check=True)


def main() -> int:
    quick = "--quick" in sys.argv
    environment = os.environ.copy()
    environment["CARGO_NET_OFFLINE"] = "true"
    python_path = str(ROOT / "python")
    environment["PYTHONPATH"] = python_path + os.pathsep + environment.get("PYTHONPATH", "")
    cargo = cargo_command()

    run(cargo + ["test", "--release", "--all-targets"], environment)
    run(cargo + ["build", "--release", "--lib", "--bins"], environment)
    run(
        [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            str(ROOT / "python" / "tests"),
            "-v",
        ],
        environment,
    )

    acceptance_path = ROOT / "target" / "release" / "rectsum-acceptance"
    acceptance_report = ROOT / "artifacts" / "acceptance-report.json"
    acceptance_command = [
        str(acceptance_path),
        "--report",
        str(acceptance_report),
    ]
    if quick:
        acceptance_command.append("--quick")
    run(acceptance_command, environment)

    benchmark_report = ROOT / "artifacts" / "benchmark-report.json"
    run(
        [
            str(ROOT / "target" / "release" / "rectsum-bench"),
            "--json",
            str(benchmark_report),
        ],
        environment,
    )

    with acceptance_report.open("r", encoding="utf-8") as handle:
        report = json.load(handle)
    print("\n================ Acceptance summary ================")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:12000])
    if not report.get("overall_passed"):
        print("Acceptance gates failed", file=sys.stderr)
        return 1
    print("All Rust/Python tests and acceptance gates passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
