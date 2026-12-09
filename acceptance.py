#!/usr/bin/env python3
"""Run the Rust differential/lifecycle acceptance suite."""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import sys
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


def main() -> int:
    ARTIFACTS.mkdir(exist_ok=True)
    cargo, env = discover_cargo()
    report = ARTIFACTS / "acceptance-report.json"
    command = [
        *cargo,
        "run",
        "--release",
        "--bin",
        "merge_acceptance",
        "--",
        "--json",
        str(report),
    ]
    print("== Rust acceptance ==")
    proc = subprocess.run(command, cwd=ROOT, env=env)
    if proc.returncode != 0:
        return proc.returncode

    data = json.loads(report.read_text(encoding="utf-8"))
    if data.get("status") != "pass" or data.get("passed_count") != data.get("check_count"):
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 1
    print(f"acceptance passed: {data['passed_count']}/{data['check_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
