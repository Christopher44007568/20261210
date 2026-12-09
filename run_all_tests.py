#!/usr/bin/env python3
"""One-command acceptance for the gzflow gzip/zlib streaming component.

The script builds the C11 library/CLI/tests/benchmark, runs the deterministic
C regression suite, exercises the CLI under byte/random/block chunking, checks
failure isolation and checksum contracts, and runs the 160 MB/s / 1.2x window
gates.  Only the Python standard library is required.
"""

from __future__ import annotations

import gzip
import json
import os
import random
import shutil
import subprocess
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
CORPUS_DIR = ARTIFACTS / "acceptance-corpus"
OUTPUT_DIR = ARTIFACTS / "acceptance-cli-output"
FAILURE_DIR = ARTIFACTS / "acceptance-failures"
CLI = ROOT / "build" / "gzflow"
TEST_BIN = ROOT / "build" / "test_gzflow"
BENCH_BIN = ROOT / "build" / "gzflow_bench"
DICT_TOOL = ROOT / "build" / "make_dict_fixture"

CHUNK_SIZES = (1, 2, 3, 7, 16, 64, 257, 4096)
RANDOM_SEEDS = (1, 20261210)


def run_command(command: list[str], *, check: bool = True,
                timeout: int | None = 300) -> subprocess.CompletedProcess[str]:
    printable = " ".join(str(part) for part in command)
    print(f"$ {printable}", flush=True)
    completed = subprocess.run(
        [str(part) for part in command], cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    if completed.stdout:
        tail = completed.stdout if len(completed.stdout) <= 12000 else \
            completed.stdout[-12000:]
        print(tail, end="" if tail.endswith("\n") else "\n")
    if check and completed.returncode != 0:
        raise SystemExit(
            f"command failed with exit {completed.returncode}: {printable}")
    return completed


def write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build() -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    run_command(["make", "all"], timeout=180)
    for path in (CLI, TEST_BIN, BENCH_BIN):
        if not path.is_file() or not os.access(path, os.X_OK):
            raise SystemExit(f"missing executable: {path}")
    compiler = shutil.which("cc") or "cc"
    run_command([
        compiler, "-std=c11", "-O2", "-Wall", "-Wextra",
        "-Iinclude", "-Isrc", "-Itools",
        str(ROOT / "tools" / "make_dict_fixture.c"),
        "-l:libz.so.1", "-o", str(DICT_TOOL),
    ], timeout=120)
    if not DICT_TOOL.is_file() or not os.access(DICT_TOOL, os.X_OK):
        raise SystemExit("missing dictionary fixture generator")


def run_unit_tests() -> dict:
    report_path = ARTIFACTS / "unit-report.json"
    run_command([TEST_BIN, "--report", report_path], timeout=180)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not report.get("ok") or report.get("failures") != 0:
        raise SystemExit(f"C unit tests failed: {report}")
    print(f"C regression: {report['checks']} checks passed")
    return report


def build_corpus() -> list[dict[str, object]]:
    shutil.rmtree(CORPUS_DIR, ignore_errors=True)
    shutil.rmtree(OUTPUT_DIR, ignore_errors=True)
    shutil.rmtree(FAILURE_DIR, ignore_errors=True)
    CORPUS_DIR.mkdir(parents=True)
    OUTPUT_DIR.mkdir(parents=True)
    FAILURE_DIR.mkdir(parents=True)

    empty = b""
    tiny = b"gzflow chunk parity and member boundary test\n" * 16
    repeat = (b"ABCDEFGHijklmnop-0123456789-" * 2048)  # 64 KiB
    rng = random.Random(20261210)
    mixed = rng.randbytes(1 << 20)
    text = (b"The quick brown fox jumps over the lazy dog. "
            b"gzflow preserves every byte across cuts.\n") * 20000

    cases: list[dict[str, object]] = []

    def add(name: str, raw: bytes, encoded: bytes, kind: str) -> None:
        raw_path = CORPUS_DIR / f"{name}.raw"
        encoded_path = CORPUS_DIR / f"{name}.{kind}"
        write_file(raw_path, raw)
        write_file(encoded_path, encoded)
        cases.append({
            "name": name, "raw": raw, "encoded": encoded,
            "encoded_path": encoded_path, "raw_path": raw_path,
        })

    add("gzip-empty", empty, gzip.compress(empty, compresslevel=9, mtime=0),
        "gz")
    add("gzip-tiny", tiny, gzip.compress(tiny, compresslevel=6, mtime=0), "gz")
    add("gzip-repeat", repeat,
        gzip.compress(repeat, compresslevel=6, mtime=0), "gz")
    add("gzip-text", text,
        gzip.compress(text, compresslevel=6, mtime=0), "gz")
    add("gzip-mixed", mixed,
        gzip.compress(mixed, compresslevel=6, mtime=0), "gz")
    add("zlib-tiny", tiny, zlib.compress(tiny, 6), "zz")
    add("zlib-repeat", repeat, zlib.compress(repeat, 6), "zz")

    concat_raw = tiny + repeat + mixed[:131072]
    concat_encoded = (
        gzip.compress(tiny, compresslevel=9, mtime=0) +
        zlib.compress(repeat, 6) +
        gzip.compress(mixed[:131072], compresslevel=6, mtime=0)
    )
    add("concat-mixed", concat_raw, concat_encoded, "cat")

    concat_gzip_raw = tiny + text[:100000] + repeat
    concat_gzip_encoded = (
        gzip.compress(tiny, compresslevel=6, mtime=0) +
        gzip.compress(text[:100000], compresslevel=6, mtime=0) +
        gzip.compress(repeat, compresslevel=9, mtime=0)
    )
    add("concat-gzip", concat_gzip_raw, concat_gzip_encoded, "cat")
    return cases


def check_cli_matrix(cases: list[dict[str, object]]) -> tuple[int, int]:
    combinations = 0
    random_runs = 0

    for case in cases:
        name = str(case["name"])
        raw = bytes(case["raw"])  # type: ignore[arg-type]
        input_path = Path(str(case["encoded_path"]))

        for chunk in CHUNK_SIZES:
            output_path = OUTPUT_DIR / f"{name}.chunk{chunk}.out"
            completed = run_command([
                CLI, "decode", "--chunk", str(chunk), str(input_path),
                str(output_path),
            ], check=False, timeout=240)
            combinations += 1
            if completed.returncode != 0:
                raise SystemExit(
                    f"CLI chunk matrix failed for {name} chunk={chunk}: "
                    f"exit {completed.returncode}\n{completed.stdout}")
            actual = output_path.read_bytes()
            if actual != raw:
                raise SystemExit(
                    f"CLI output mismatch for {name} chunk={chunk}: "
                    f"expected {len(raw)} bytes, got {len(actual)}")

        for seed in RANDOM_SEEDS:
            output_path = OUTPUT_DIR / f"{name}.random{seed}.out"
            completed = run_command([
                CLI, "decode", "--random-seed", str(seed),
                str(input_path), str(output_path),
            ], check=False, timeout=240)
            random_runs += 1
            if completed.returncode != 0:
                raise SystemExit(
                    f"CLI random chunk failed for {name} seed={seed}: "
                    f"{completed.stdout}")
            if output_path.read_bytes() != raw:
                raise SystemExit(
                    f"CLI random chunk output mismatch for {name} seed={seed}")

        run_command([CLI, "test", "--chunk", "3", str(input_path)],
                    timeout=240)

    concat = next(case for case in cases if case["name"] == "concat-mixed")
    concat_input = Path(str(concat["encoded_path"]))
    reports: dict[str, object] = {}
    for label, args in (
        ("byte", ["--chunk", "1"]),
        ("block", ["--chunk", "4096"]),
        ("random", ["--random-seed", "777"]),
    ):
        completed = run_command([CLI, "info", *args, str(concat_input)],
                                timeout=240)
        try:
            reports[label] = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"invalid CLI info JSON for {label}: {exc}")
    if reports["byte"]["member_count"] != 3:  # type: ignore[index]
        raise SystemExit("concat CLI info did not report three members")
    if reports["byte"]["members"] != reports["block"]["members"] or \
            reports["byte"]["members"] != reports["random"]["members"]:  # type: ignore[index]
        raise SystemExit("CLI member division differs across chunking modes")
    print(f"CLI matrix: {combinations} fixed-chunk and {random_runs} random "
          "decodes matched; member reports are chunk-invariant")
    return combinations, random_runs


def check_failure_contracts(cases: list[dict[str, object]]) -> None:
    gzip_tiny = next(case for case in cases if case["name"] == "gzip-tiny")
    zlib_tiny = next(case for case in cases if case["name"] == "zlib-tiny")
    repeat = next(case for case in cases if case["name"] == "gzip-repeat")
    gz_path = Path(str(gzip_tiny["encoded_path"]))
    zz_path = Path(str(zlib_tiny["encoded_path"]))
    repeat_path = Path(str(repeat["encoded_path"]))
    gz = gz_path.read_bytes()
    zz = zz_path.read_bytes()

    truncated_path = FAILURE_DIR / "gzip-truncated.gz"
    write_file(truncated_path, gz[:-4])
    completed = run_command([
        CLI, "test", "--chunk", "7", "--report",
        str(FAILURE_DIR / "truncated.json"), str(truncated_path),
    ], check=False)
    if completed.returncode == 0:
        raise SystemExit("truncated gzip was reported as success")
    trunc_report = json.loads((FAILURE_DIR / "truncated.json").read_text())
    if trunc_report["ok"] is not False or \
            trunc_report["status"] != "truncated compressed stream":
        raise SystemExit(f"unexpected truncation report: {trunc_report}")

    bad_crc_path = FAILURE_DIR / "gzip-bad-crc.gz"
    bad_crc = bytearray(gz)
    bad_crc[-8] ^= 0x01
    write_file(bad_crc_path, bytes(bad_crc))
    bad_output = FAILURE_DIR / "bad-crc-output.bin"
    bad_report = FAILURE_DIR / "bad-crc.json"
    completed = run_command([
        CLI, "decode", "--chunk", "1", "--report", str(bad_report),
        str(bad_crc_path), str(bad_output),
    ], check=False)
    if completed.returncode == 0:
        raise SystemExit("checksum-corrupt gzip was decoded successfully")
    if bad_output.exists():
        raise SystemExit("checksum-corrupt output was published")
    crc_report = json.loads(bad_report.read_text())
    if crc_report["status"] != "member checksum mismatch" or \
            crc_report["member_count"] != 0:
        raise SystemExit(f"unexpected bad CRC report: {crc_report}")

    bad_first_path = FAILURE_DIR / "bad-first-then-valid.gz"
    write_file(bad_first_path, bytes(bad_crc) + repeat_path.read_bytes())
    isolation_output = FAILURE_DIR / "bad-first-output.bin"
    isolation_report = FAILURE_DIR / "bad-first.json"
    completed = run_command([
        CLI, "decode", "--chunk", "3", "--report", str(isolation_report),
        str(bad_first_path), str(isolation_output),
    ], check=False)
    if completed.returncode == 0:
        raise SystemExit("bad first member followed by valid member succeeded")
    if isolation_output.exists():
        raise SystemExit("later valid member output was published after bad head")
    isolation = json.loads(isolation_report.read_text())
    if isolation["status"] != "member checksum mismatch" or \
            isolation["member_count"] != 0:
        raise SystemExit(f"bad-member isolation report wrong: {isolation}")
    if isolation["error_offset"] != len(bad_crc) - 8:
        raise SystemExit(
            f"error offset {isolation['error_offset']} is not first bad trailer")

    bad_zlib_path = FAILURE_DIR / "zlib-bad-adler.zz"
    bad_zlib = bytearray(zz)
    bad_zlib[-4] ^= 0xFF
    write_file(bad_zlib_path, bytes(bad_zlib))
    completed = run_command([
        CLI, "test", "--chunk", "11", str(bad_zlib_path),
    ], check=False)
    if completed.returncode == 0:
        raise SystemExit("corrupt zlib Adler checksum was accepted")

    print("Failure contracts: truncation, CRC/Adler errors, no-output and "
          "bad-member isolation all passed")


def check_dictionary_cli() -> None:
    dictionary_path = CORPUS_DIR / "preset-dictionary.bin"
    payload_path = CORPUS_DIR / "dictionary-payload.raw"
    encoded_path = CORPUS_DIR / "dictionary-member.zdd"
    run_command([DICT_TOOL, dictionary_path, payload_path, encoded_path],
                timeout=60)

    output_path = OUTPUT_DIR / "dictionary-cli.out"
    run_command([
        CLI, "decode", "--chunk", "1", "--dictionary", dictionary_path,
        encoded_path, output_path,
    ], timeout=120)
    if output_path.read_bytes() != payload_path.read_bytes():
        raise SystemExit("CLI dictionary decode output mismatch")

    missing_output = FAILURE_DIR / "dictionary-missing-output.bin"
    missing_report = FAILURE_DIR / "dictionary-missing.json"
    completed = run_command([
        CLI, "decode", "--chunk", "1", "--report", missing_report,
        encoded_path, missing_output,
    ], check=False, timeout=120)
    if completed.returncode == 0:
        raise SystemExit("FDICT stream accepted without dictionary")
    if missing_output.exists():
        raise SystemExit("missing-dictionary run published output")
    report = json.loads(missing_report.read_text())
    if report["status"] != "dictionary missing or mismatch":
        raise SystemExit(f"unexpected missing-dictionary report: {report}")

    wrong_dictionary = FAILURE_DIR / "wrong-dictionary.bin"
    dictionary = bytearray(dictionary_path.read_bytes())
    dictionary[0] ^= 0xFF
    write_file(wrong_dictionary, bytes(dictionary))
    wrong_output = FAILURE_DIR / "dictionary-wrong-output.bin"
    completed = run_command([
        CLI, "decode", "--chunk", "3", "--dictionary", wrong_dictionary,
        encoded_path, wrong_output,
    ], check=False, timeout=120)
    if completed.returncode == 0:
        raise SystemExit("wrong preset dictionary was accepted")
    if wrong_output.exists():
        raise SystemExit("wrong-dictionary run published output")
    print("Dictionary CLI: FDICT stream works with correct dictionary and "
          "fails closed for missing/wrong dictionary")


def run_benchmark(mode: str, report_name: str, iterations: int = 5) -> dict:
    report_path = ARTIFACTS / report_name
    completed = run_command([
        BENCH_BIN, "--bytes", "67108864",
        "--iterations", str(iterations), "--mode", mode,
        "--report", str(report_path),
    ], timeout=240, check=False)
    if completed.returncode != 0:
        raise SystemExit(f"benchmark {mode} failed: {completed.stdout}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not report.get("pass"):
        raise SystemExit(f"benchmark gate failed for {mode}: {report}")
    if report["best_mb_per_s"] < 160.0:
        raise SystemExit(
            f"{mode} throughput {report['best_mb_per_s']} < 160 MB/s")
    if report["buffer_ratio"] > 1.2:
        raise SystemExit(
            f"{mode} memory ratio {report['buffer_ratio']} > 1.2")
    print(f"Benchmark {mode}: best {report['best_mb_per_s']:.2f} MB/s, "
          f"aux/window {report['buffer_ratio']:.4f}")
    return report


def main() -> int:
    started = time.time()
    build()
    unit_report = run_unit_tests()
    cases = build_corpus()
    combinations, random_runs = check_cli_matrix(cases)
    check_failure_contracts(cases)
    check_dictionary_cli()
    stream_bench = run_benchmark("stream", "benchmark-stream.json", 5)
    strict_bench = run_benchmark("strict", "benchmark-strict.json", 9)

    summary = {
        "ok": True,
        "unit_checks": unit_report["checks"],
        "unit_failures": unit_report["failures"],
        "cli_fixed_chunk_combinations": combinations,
        "cli_random_runs": random_runs,
        "cli_corpus_cases": len(cases),
        "dictionary_cli": True,
        "threshold_mb_per_s": 160.0,
        "memory_ratio_limit": 1.2,
        "stream_best_mb_per_s": stream_bench["best_mb_per_s"],
        "stream_buffer_ratio": stream_bench["buffer_ratio"],
        "strict_best_mb_per_s": strict_bench["best_mb_per_s"],
        "strict_buffer_ratio": strict_bench["buffer_ratio"],
        "elapsed_seconds": round(time.time() - started, 3),
    }
    (ARTIFACTS / "run-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    print("\nACCEPTANCE PASS")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
