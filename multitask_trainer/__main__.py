from __future__ import annotations

import argparse

from .acceptance import run_acceptance
from .benchmark import main as benchmark_main


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-task trainer")
    parser.add_argument("--check", action="store_true", help="run fast numerical and memory checks")
    parser.add_argument("--benchmark", action="store_true", help="run throughput gate")
    parser.add_argument("--json", action="store_true", help="emit JSON where supported")
    args = parser.parse_args()
    if args.benchmark:
        return benchmark_main([] if not args.json else ["--json"])
    report = run_acceptance()
    for line in report["lines"]:
        print(line)
    print("RESULT:", "PASS" if report["passed"] else "FAIL")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
