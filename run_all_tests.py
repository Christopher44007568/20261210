#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
WORK = Path(os.environ.get("IUTF8_WORK", "/tmp/iutf8-run-all"))
BIN = ROOT / "build" / "iutf8"
TEST_CORE = ROOT / "build" / "test_iutf8"

os.environ["PATH"] = str(Path.home() / ".local" / "bin") + os.pathsep + os.environ.get("PATH", "")

CHUNK_STRATEGIES = [
    ["--chunk", "1"],
    ["--chunk", "2"],
    ["--chunk", "3"],
    ["--chunk", "5"],
    ["--chunk", "7"],
    ["--chunk", "13"],
    ["--chunk", "64"],
    ["--chunk", "257"],
    ["--chunk", "4096"],
    ["--chunk", "0"],
    ["--random-seed", "20261210"],
    ["--random-seed", "777", "--random-max", "31"],
]

EDGE_BYTES = bytes([
    0xEF, 0xBB, 0xBF, 0x41, 0x80, 0xBF, 0xC0, 0x80, 0xC1, 0xBF,
    0xC2, 0x80, 0xDF, 0xBF, 0xE0, 0x7F, 0xE0, 0x80, 0x80, 0xE0,
    0x9F, 0xBF, 0xE0, 0xA0, 0x80, 0xE0, 0xBF, 0xBF, 0xED, 0x7F,
    0xED, 0x80, 0x80, 0xED, 0x9F, 0xBF, 0xED, 0xA0, 0x80,
    0xED, 0xBF, 0xBF, 0xEE, 0x80, 0x80, 0xEF, 0xBF, 0xBD,
    0xF0, 0x80, 0x80, 0x80, 0xF0, 0x90, 0x80, 0x80,
    0xF0, 0xBF, 0xBF, 0xBF, 0xF4, 0x8F, 0xBF, 0xBF,
    0xF4, 0x90, 0x80, 0x80, 0xF5, 0x80, 0x80, 0x80,
    0xF7, 0xBF, 0xBF, 0xBF, 0xF8, 0x80, 0x80, 0x80, 0x80,
    0xFB, 0xBF, 0xBF, 0xBF, 0xBF, 0xFC, 0x80, 0x80, 0x80,
    0xFD, 0xBF, 0xBF, 0xBF, 0xBF, 0xBF, 0xFE, 0xFF, 0xFF, 0x80,
])


def log(message: str) -> None:
    print(f"[run_all] {message}", flush=True)


def run_command(command: list[str], *, check: bool = True,
                timeout: int | None = 120) -> subprocess.CompletedProcess[str]:
    process = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if check and process.returncode != 0:
        print(process.stdout)
        print(process.stderr, file=sys.stderr)
        raise SystemExit(f"command failed ({process.returncode}): {' '.join(command)}")
    return process


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def build_project() -> dict:
    log("building C11 project with Make")
    started = time.monotonic()
    process = run_command(["make", "all"], timeout=180)
    if not BIN.is_file() or not TEST_CORE.is_file():
        raise SystemExit("build did not produce expected binaries")
    return {"seconds": round(time.monotonic() - started, 3),
            "stdout_tail": process.stdout[-2000:]}


def run_c_unit_tests() -> dict:
    log("running C regression suite")
    process = run_command([str(TEST_CORE)], timeout=180)
    match = re.search(
        r"IUTF8_UNIT checks=(\d+) failures=(\d+) decoder_size=(\d+)",
        process.stdout,
    )
    if match is None:
        print(process.stdout)
        print(process.stderr, file=sys.stderr)
        raise SystemExit("could not parse C unit report")
    report = {
        "returncode": process.returncode,
        "checks": int(match.group(1)),
        "failures": int(match.group(2)),
        "decoder_state_bytes": int(match.group(3)),
        "output": process.stdout.strip(),
    }
    write_json(ARTIFACTS / "unit-report.json", report)
    if report["failures"] != 0:
        raise SystemExit("C unit tests failed")
    return report


def make_corpora() -> dict[str, Path]:
    WORK.mkdir(parents=True, exist_ok=True)
    edge_path = WORK / "edge.bin"
    edge_path.write_bytes(EDGE_BYTES * 250)

    rng = random.Random(1001001)
    random_bytes = bytearray(EDGE_BYTES * 120)
    random_bytes.extend(rng.randbytes(180_000))
    random_bytes.extend(EDGE_BYTES[:40] * 500)
    random_path = WORK / "random-bytes.bin"
    random_path.write_bytes(random_bytes)

    alphabet = [
        0x09, 0x0A, 0x20, 0x21, 0x41, 0x65, 0xC0, 0xE9, 0x100,
        0x300, 0x301, 0x302, 0x308, 0x344, 0x345, 0x200B, 0x200C,
        0x200D, 0xFEFF, 0x0905, 0x093F, 0x094D, 0x0947, 0x09BE,
        0x09CB, 0x0B47, 0x0B3E, 0x0B4B, 0x1100, 0x1161, 0x11A8,
        0xAC00, 0xAC01, 0x1F82, 0x1F83, 0xFB01, 0xFB2C, 0x1D160,
        0x1F600, 0x1F468, 0x1F4BB,
    ]
    for codepoint in range(0x110000):
        if unicodedata.combining(chr(codepoint)) or 0x0900 <= codepoint <= 0x0D7F \
                or 0x1100 <= codepoint <= 0x11FF or 0xAC00 <= codepoint <= 0xD7A3:
            alphabet.append(codepoint)
    rng = random.Random(20261210)
    text = "".join(chr(rng.choice(alphabet)) for _ in range(140_000))

    pairs: list[tuple[int, int]] = []
    for codepoint in range(0x110000):
        decomposed = unicodedata.normalize("NFD", chr(codepoint))
        for first, second in zip(decomposed, decomposed[1:]):
            composed = unicodedata.normalize("NFC", first + second)
            if len(composed) == 1:
                pairs.append((ord(first), ord(second)))
    rng.shuffle(pairs)
    text += "\n" + "".join(chr(first) + chr(second) for first, second in pairs[:8000])
    paragraph = (
        "The quick brown fox；café résumé naïve über。"
        "e\u0301 e\u0300 A\u0308；中文规范化与错误偏移；"
        "한글 가나다라；😀🚀🧑\u200d💻。\n"
    )
    text += paragraph * 12_000
    unicode_path = WORK / "unicode-text.txt"
    unicode_path.write_text(text, encoding="utf-8")
    bom_path = WORK / "unicode-bom.txt"
    bom_path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))

    separated = "e\u0301".encode("utf-8") + b"\xed\xa0\x80" + "A\u0308".encode("utf-8")
    separated_path = WORK / "normalize-error-separator.bin"
    separated_path.write_bytes(separated)
    return {
        "edge": edge_path,
        "random_bytes": random_path,
        "unicode": unicode_path,
        "unicode_bom": bom_path,
        "error_separator": separated_path,
    }


def run_events(path: Path, strategy: list[str], output_path: Path) -> subprocess.CompletedProcess[str]:
    return run_command(
        [str(BIN), "events", *strategy, "--bom", "strip", str(path)],
        check=False,
        timeout=180,
    )


def check_event_chunk_equivalence(path: Path, label: str) -> dict:
    log(f"event chunk equivalence: {label} ({path.stat().st_size} bytes)")
    baseline = run_events(path, ["--chunk", "0"], WORK / "unused")
    if baseline.returncode != 0:
        raise SystemExit(f"baseline events failed for {label}: {baseline.stderr}")
    baseline_lines = baseline.stdout.splitlines()
    seen_offsets: list[int] = []
    for line in baseline_lines:
        event = json.loads(line)
        if event["type"] in {"codepoint", "bom", "error"}:
            if event["offset"] < 0 or event["end"] <= event["offset"]:
                raise SystemExit(f"invalid event range in {label}: {event}")
            if seen_offsets and event["offset"] < seen_offsets[-1]:
                raise SystemExit(f"non-monotonic offset in {label}: {event}")
            seen_offsets.append(event["offset"])

    strategy_reports = []
    for strategy in CHUNK_STRATEGIES:
        process = run_events(path, strategy, WORK / "unused")
        if process.returncode != 0:
            raise SystemExit(f"events failed {label} {strategy}: {process.stderr}")
        if process.stdout != baseline.stdout:
            first = next(
                (index for index, (a, b) in enumerate(zip(baseline.stdout.splitlines(),
                                                         process.stdout.splitlines()))
                 if a != b),
                None,
            )
            raise SystemExit(
                f"event drift for {label} strategy {strategy}, first line {first}\n"
                f"baseline={baseline.stdout.splitlines()[first] if first is not None and first < len(baseline_lines) else None}\n"
                f"actual={process.stdout.splitlines()[first] if first is not None else None}"
            )
        strategy_reports.append({"strategy": strategy, "events": len(process.stdout.splitlines())})

    report = {
        "label": label,
        "input_bytes": path.stat().st_size,
        "event_lines": len(baseline_lines),
        "strategies": strategy_reports,
        "identical": True,
    }
    write_json(ARTIFACTS / f"event-equivalence-{label}.json", report)
    return report


def run_decode(path: Path, strategy: list[str], output: Path,
               report: Path, normalize: str = "none",
               bom: str = "strip") -> subprocess.CompletedProcess[str]:
    command = [
        str(BIN), "decode", *strategy, "--bom", bom,
        "--normalize", normalize, "--report", str(report),
        str(path), "-o", str(output),
    ]
    return run_command(command, check=False, timeout=240)


def check_raw_decode_equivalence(path: Path, label: str) -> dict:
    log(f"raw decode chunk equivalence: {label}")
    outputs: list[bytes] = []
    reports: list[dict] = []
    for index, strategy in enumerate(CHUNK_STRATEGIES):
        output = WORK / f"raw-{label}-{index}.out"
        report = WORK / f"raw-{label}-{index}.json"
        process = run_decode(path, strategy, output, report, "none", "strip")
        if process.returncode not in (0, 1):
            print(process.stdout)
            print(process.stderr, file=sys.stderr)
            raise SystemExit(f"raw decode failed {label} {strategy}")
        outputs.append(output.read_bytes())
        reports.append(json.loads(report.read_text(encoding="utf-8")))

    baseline_output = outputs[0]
    baseline_errors = reports[0]["errors"]
    for index, output in enumerate(outputs[1:], start=1):
        if output != baseline_output:
            raise SystemExit(f"raw output drift for {label} strategy {CHUNK_STRATEGIES[index]}")
        if reports[index]["errors"] != baseline_errors:
            raise SystemExit(f"raw error report drift for {label} strategy {CHUNK_STRATEGIES[index]}")
    return {
        "label": label,
        "output_bytes": len(baseline_output),
        "error_count": reports[0]["error_count"],
        "identical": True,
    }


def check_nfc(corpora: dict[str, Path]) -> dict:
    log("checking NFC parity with Python unicodedata and chunk invariance")
    text = corpora["unicode"].read_text(encoding="utf-8")
    expected_nfc = unicodedata.normalize("NFC", text).encode("utf-8")
    outputs: list[bytes] = []
    for index, strategy in enumerate(CHUNK_STRATEGIES):
        output = WORK / f"nfc-unicode-{index}.out"
        report = WORK / f"nfc-unicode-{index}.json"
        process = run_decode(corpora["unicode"], strategy, output, report, "nfc", "strip")
        if process.returncode != 0:
            print(process.stdout)
            print(process.stderr, file=sys.stderr)
            raise SystemExit(f"NFC decode failed strategy {strategy}: {process.stderr}")
        got = output.read_bytes()
        if got != expected_nfc:
            for offset, (actual, expected) in enumerate(zip(got, expected_nfc)):
                if actual != expected:
                    raise SystemExit(
                        f"NFC mismatch at byte {offset}: {actual:02x}!={expected:02x}\n"
                        f"actual context {got[max(0, offset-40):offset+40]!r}\n"
                        f"expected context {expected_nfc[max(0, offset-40):offset+40]!r}"
                    )
            raise SystemExit(f"NFC length mismatch got {len(got)} expected {len(expected_nfc)}")
        outputs.append(got)
    if any(output != outputs[0] for output in outputs[1:]):
        raise SystemExit("NFC chunk outputs are not identical")

    bom_text = corpora["unicode_bom"].read_bytes()[3:].decode("utf-8")
    expected_bom_strip = unicodedata.normalize("NFC", bom_text).encode("utf-8")
    for index, strategy in enumerate((["--chunk", "1"], ["--chunk", "0"],
                                      ["--random-seed", "31"])):
        output = WORK / f"nfc-bom-strip-{index}.out"
        report = WORK / f"nfc-bom-strip-{index}.json"
        process = run_decode(corpora["unicode_bom"], strategy, output, report, "nfc", "strip")
        if process.returncode != 0 or output.read_bytes() != expected_bom_strip:
            raise SystemExit(f"BOM strip NFC failed for {strategy}")

    expected_bom_pass = unicodedata.normalize(
        "NFC", "\ufeff" + bom_text
    ).encode("utf-8")
    for index, strategy in enumerate((["--chunk", "1"], ["--chunk", "4096"], ["--chunk", "0"])):
        output = WORK / f"nfc-bom-pass-{index}.out"
        report = WORK / f"nfc-bom-pass-{index}.json"
        process = run_decode(corpora["unicode_bom"], strategy, output, report, "nfc", "pass")
        if process.returncode != 0 or output.read_bytes() != expected_bom_pass:
            raise SystemExit(f"BOM pass NFC failed for {strategy}")

    separated = corpora["error_separator"]
    expected_separated = (
        unicodedata.normalize("NFC", "e\u0301").encode("utf-8") +
        unicodedata.normalize("NFC", "A\u0308").encode("utf-8")
    )
    for index, strategy in enumerate((["--chunk", "1"], ["--chunk", "0"],
                                      ["--random-seed", "9"])):
        output = WORK / f"nfc-separator-{index}.out"
        report = WORK / f"nfc-separator-{index}.json"
        process = run_decode(separated, strategy, output, report, "nfc", "strip")
        if process.returncode != 1:
            raise SystemExit(f"error separator should report recovered error, got {process.returncode}")
        if output.read_bytes() != expected_separated:
            raise SystemExit("normalization crossed an invalid sequence")
        report_data = json.loads(report.read_text(encoding="utf-8"))
        if report_data["error_count"] != 1 or report_data["errors"][0]["offset"] != 3:
            raise SystemExit(f"unexpected separator error report: {report_data['errors']}")

    report = {
        "text_characters": len(text),
        "input_bytes": corpora["unicode"].stat().st_size,
        "nfc_bytes": len(expected_nfc),
        "composition_pairs_tested": 8000,
        "strategies": len(CHUNK_STRATEGIES),
        "python_unicode_version": unicodedata.unidata_version,
        "identical": True,
        "python_reference_match": True,
        "bom_modes": ["strip-first", "pass-first"],
        "error_boundary_normalization": True,
    }
    write_json(ARTIFACTS / "nfc-parity-report.json", report)
    return report


def run_benchmarks(unit_report: dict) -> dict:
    log("running decode throughput benchmark (64 MiB, best of 7)")
    decode_process = run_command([
        str(BIN), "bench", "--bytes", str(64 * 1024 * 1024),
        "--runs", "7", "--mode", "decode", "--chunk", "65536",
    ], timeout=180)
    decode_bench = json.loads(decode_process.stdout.strip().splitlines()[-1])
    write_json(ARTIFACTS / "benchmark-decode.json", decode_bench)

    log("running NFC throughput benchmark (32 MiB, best of 3)")
    nfc_process = run_command([
        str(BIN), "bench", "--bytes", str(32 * 1024 * 1024),
        "--runs", "3", "--mode", "nfc", "--chunk", "65536",
    ], timeout=180)
    nfc_bench = json.loads(nfc_process.stdout.strip().splitlines()[-1])
    write_json(ARTIFACTS / "benchmark-nfc.json", nfc_bench)

    decode_decimal_mb_s = decode_bench["best_mib_per_s"] * 1024 * 1024 / 1_000_000
    gates = {
        "decode_throughput_400_mb_decimal": decode_decimal_mb_s >= 400.0,
        "decoder_state_within_32k": decode_bench["decoder_state_bytes"] <= 32768,
        "nfc_state_within_32k": decode_bench["nfc_state_bytes"] <= 32768,
        "c_unit_failures_zero": unit_report["failures"] == 0,
    }
    benchmark_summary = {
        "decode": decode_bench,
        "decode_best_decimal_mb_per_s": round(decode_decimal_mb_s, 3),
        "nfc": nfc_bench,
        "gates": gates,
    }
    write_json(ARTIFACTS / "benchmark-summary.json", benchmark_summary)
    if not all(gates.values()):
        raise SystemExit(f"performance/resource gate failed: {gates}")
    return benchmark_summary


def main() -> int:
    started = time.monotonic()
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    build_report = build_project()
    unit_report = run_c_unit_tests()
    corpora = make_corpora()
    event_reports = [
        check_event_chunk_equivalence(corpora["edge"], "edge"),
        check_event_chunk_equivalence(corpora["random_bytes"], "random-bytes"),
    ]
    raw_reports = [
        check_raw_decode_equivalence(corpora["edge"], "edge"),
        check_raw_decode_equivalence(corpora["random_bytes"], "random-bytes"),
    ]
    nfc_report = check_nfc(corpora)
    benchmark_report = run_benchmarks(unit_report)

    summary = {
        "ok": True,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "build": build_report,
        "unit": unit_report,
        "event_equivalence": event_reports,
        "raw_decode_equivalence": raw_reports,
        "nfc": nfc_report,
        "benchmark": benchmark_report,
    }
    write_json(ARTIFACTS / "run-summary.json", summary)
    log("ALL CHECKS PASSED")
    log(
        f"C checks={unit_report['checks']} failures=0; "
        f"decode best={benchmark_report['decode_best_decimal_mb_per_s']} MB/s "
        f"({benchmark_report['decode']['best_mib_per_s']:.2f} MiB/s); "
        f"decoder state={unit_report['decoder_state_bytes']} bytes; "
        f"NFC state={benchmark_report['decode']['nfc_state_bytes']} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
