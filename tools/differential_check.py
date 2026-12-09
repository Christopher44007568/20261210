#!/usr/bin/env python3
"""Compare chunk modes and, when available, cross-check fixtures with WABT."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "wasmflow-validate"

KEYS = [
    "ok", "error_code", "message", "offset", "token_offset",
    "imports", "exports", "custom_sections", "section_count",
    "type_count", "function_count", "table_count", "memory_count",
    "global_count", "export_count", "element_count", "code_count",
    "data_count", "instruction_count",
]


def run_cli(path: Path, chunk: int) -> dict:
    result = subprocess.run(
        [str(CLI), "validate", "--json", f"--chunk-size={chunk}", str(path)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode not in (0, 3):
        raise AssertionError(
            f"CLI failed for {path} chunk={chunk}: {result.stderr.decode()}"
        )
    return json.loads(result.stdout)


def find_wabt_validator() -> str | None:
    env = os.environ.get("WASM_VALIDATE")
    if env and Path(env).exists():
        return env
    found = shutil.which("wasm-validate")
    if found:
        return found
    candidate = Path("/tmp/wabt/bin/wasm-validate")
    return str(candidate) if candidate.exists() else None


def main() -> int:
    if not CLI.exists():
        print("differential: build/wasmflow-validate is missing", file=sys.stderr)
        return 2
    fixtures = sorted((ROOT / "tests" / "fixtures").glob("*.wasm"))
    if not fixtures:
        print("differential: no fixtures")
        return 1

    wabt = find_wabt_validator()
    failures = 0
    for fixture in fixtures:
        whole = run_cli(fixture, 65536)
        bytewise = run_cli(fixture, 1)
        if {key: whole[key] for key in KEYS} != {
            key: bytewise[key] for key in KEYS
        }:
            failures += 1
            print(f"DIFF chunk equivalence: {fixture.name}")
        else:
            print(f"CHUNK OK {fixture.name}: valid={whole['ok']} "
                  f"offset={whole['offset']} exports={len(whole['exports'])}")

        if wabt:
            result = subprocess.run(
                [wabt, "--enable-all", str(fixture)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode != 0:
                failures += 1
                print(f"WABT rejected {fixture.name}:\n"
                      f"{result.stderr.decode()[:2000]}")
            else:
                print(f"WABT OK   {fixture.name}")
        else:
            print(f"WABT SKIP {fixture.name} (set WASM_VALIDATE to enable)")

    print(f"differential: {len(fixtures)} fixtures, {failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
