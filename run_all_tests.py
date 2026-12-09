#!/usr/bin/env python3
"""One-command validation for mhf.

Runs the Python unittest suite (which drives the C++ CLI) and then the full
independent acceptance harness (exact-oracle cross-check on an adversarial
batch, shard-order/thread/duplication invariance, exact-boundary micro
cases, the 5M records/s performance gate and the linear-memory gate).

Writes artifacts/run-all-report.json and exits non-zero if any stage fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ART = ROOT / "artifacts"
ART.mkdir(exist_ok=True)


def run_stage(name: str, cmd: list[str]) -> dict:
    print(f"\n===== stage: {name} =====", flush=True)
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=ROOT)
    elapsed = time.perf_counter() - t0
    result = {"name": name, "cmd": cmd, "returncode": proc.returncode,
              "elapsed_seconds": round(elapsed, 2), "ok": proc.returncode == 0}
    print(f"----- {name}: {'OK' if result['ok'] else 'FAILED'} "
          f"({elapsed:.1f}s) -----", flush=True)
    return result


def main() -> int:
    stages = [
        run_stage("build", ["make", "build"]),
        run_stage("unit-tests", [sys.executable, "-m", "unittest", "discover",
                                 "-s", "tests", "-v"]),
        run_stage("acceptance", [sys.executable, "acceptance.py"]),
    ]
    acceptance_report = None
    acc_path = ART / "acceptance_report.json"
    if acc_path.exists():
        acceptance_report = json.loads(acc_path.read_text(encoding="utf-8"))

    report = {
        "tool": "mhf",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "stages": stages,
        "all_passed": all(s["ok"] for s in stages),
        "acceptance_overall_pass": (acceptance_report or {}).get("overall_pass"),
        "acceptance_checks": (len(acceptance_report.get("checks", []))
                              if acceptance_report else 0),
        "performance": (acceptance_report or {}).get("performance"),
        "memory": (acceptance_report or {}).get("memory"),
    }
    (ART / "run-all-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote {ART / 'run-all-report.json'}")
    print(f"ALL_PASSED={report['all_passed']}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
