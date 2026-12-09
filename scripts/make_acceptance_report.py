#!/usr/bin/env python3
from __future__ import annotations

import json
import platform
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
VALIDATION = ARTIFACTS / "validation"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def parse_test_log() -> dict[str, int | str | bool]:
    log = read_text(VALIDATION / "run-tests.log")
    match = re.search(r"stable_partition checks=(\d+) failures=(\d+)", log)
    if not match:
        return {"available": False, "checks": 0, "failures": -1, "passed": False}
    checks = int(match.group(1))
    failures = int(match.group(2))
    return {
        "available": True,
        "checks": checks,
        "failures": failures,
        "passed": failures == 0 and "ALL STABLE PARTITION TESTS PASSED" in log,
    }


def sanitizer_status(name: str, log_name: str, success_marker: str) -> dict[str, object]:
    log = read_text(VALIDATION / log_name)
    error_patterns = [
        "ERROR: AddressSanitizer",
        "runtime error:",
        "WARNING: ThreadSanitizer",
        "data race",
        "FATAL: ThreadSanitizer",
    ]
    found = [pattern for pattern in error_patterns if pattern in log]
    return {
        "name": name,
        "log": f"artifacts/validation/{log_name}",
        "passed": success_marker in log and not found,
        "diagnostic_markers": found,
    }


def load_benchmark(name: str) -> dict[str, object] | None:
    path = ARTIFACTS / name
    if not path.exists():
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    return {
        "file": f"artifacts/{name}",
        "workload": report.get("workload"),
        "records": report.get("config", {}).get("records"),
        "record_size_bytes": report.get("config", {}).get("record_size_bytes"),
        "threads_used": report.get("config", {}).get("threads_used"),
        "speedup_median": report.get("comparison", {}).get("speedup_median"),
        "required_speedup": report.get("comparison", {}).get("required_speedup"),
        "speed_gate_passed": report.get("comparison", {}).get("speed_gate_passed"),
        "auxiliary_ratio": report.get("memory", {}).get(
            "auxiliary_ratio_to_record_storage"
        ),
        "memory_gate_passed": report.get("memory", {}).get("memory_gate_passed"),
        "correctness_passed": report.get("correctness", {}).get("passed"),
        "overall_passed": report.get("overall_passed"),
    }


def main() -> int:
    benchmark_names = sorted(
        path.name for path in ARTIFACTS.glob("benchmark*.json") if path.is_file()
    )
    benchmarks = [
        item for name in benchmark_names if (item := load_benchmark(name)) is not None
    ]
    tests = parse_test_log()
    asan = sanitizer_status("address-undefined-sanitizer", "asan.log",
                            "ALL STABLE PARTITION TESTS PASSED")
    tsan = sanitizer_status("thread-sanitizer", "tsan.log",
                            "ALL STABLE PARTITION TESTS PASSED")

    primary = next((item for item in benchmarks
                    if item["file"] == "artifacts/benchmark-report.json"), None)
    requirements = {
        "correctness_and_order": bool(tests.get("passed")),
        "primary_speedup_at_least_5x": bool(primary and primary["speed_gate_passed"]),
        "auxiliary_memory_at_most_1_2x": bool(
            primary and primary["memory_gate_passed"]
        ),
        "asan_ubsan_clean": bool(asan["passed"]),
        "tsan_clean": bool(tsan["passed"]),
    }
    accepted = all(requirements.values())

    acceptance = {
        "uid": "5-0137",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "accepted" if accepted else "needs_attention",
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": __import__("os").cpu_count(),
        },
        "tests": tests,
        "sanitizers": [asan, tsan],
        "benchmarks": benchmarks,
        "requirements": requirements,
    }

    output = ARTIFACTS / "acceptance-report.json"
    output.write_text(json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(f"Wrote {output}")
    print(json.dumps(requirements, ensure_ascii=False, indent=2))
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
