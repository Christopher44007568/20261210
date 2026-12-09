#!/usr/bin/env python3
"""Reproducible throughput and connection-memory gate for the MQTT 5 parser.

The strict speed/memory gate is measured against the C11 streaming core used by
the optional ctypes binding.  The pure-Python implementation is the readable
reference and test oracle; rich Python object construction is intentionally
not the high-throughput hot path.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NATIVE_BENCH = ROOT / "native" / "bench_mqtt5_native"
BUILD_SCRIPT = ROOT / "native" / "build_native.sh"

SPEED_LIMIT_MB_S = 350.0
MEMORY_LIMIT_BYTES = 96 * 1024

WORKLOADS = [
    {
        "name": "small_iot_4k_segments",
        "packet_count": 200_000,
        "payload_size": 64,
        "chunk_size": 4096,
    },
    {
        "name": "small_iot_64k_segments",
        "packet_count": 200_000,
        "payload_size": 64,
        "chunk_size": 65_536,
    },
    {
        "name": "medium_1k_payloads",
        "packet_count": 20_000,
        "payload_size": 1024,
        "chunk_size": 65_536,
    },
    {
        "name": "large_16k_payloads",
        "packet_count": 2_000,
        "payload_size": 16_384,
        "chunk_size": 65_536,
    },
]


def ensure_native_benchmark() -> None:
    if NATIVE_BENCH.is_file():
        return
    subprocess.run(["bash", str(BUILD_SCRIPT)], cwd=ROOT, check=True)


def run_native_workload(workload: dict[str, int | str]) -> dict[str, object]:
    command = [
        str(NATIVE_BENCH),
        str(workload["packet_count"]),
        str(workload["payload_size"]),
        str(workload["chunk_size"]),
    ]
    started = time.perf_counter()
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    wall_seconds = time.perf_counter() - started
    if result.returncode != 0:
        raise RuntimeError(f"native benchmark failed for {workload['name']}: {result.stderr}")

    throughput_match = re.search(r"throughput=([0-9.]+)", result.stdout)
    bytes_match = re.search(r"bytes=(\d+)", result.stdout)
    packets_match = re.search(r"packets=(\d+) expected=(\d+)", result.stdout)
    memory_match = re.search(r"native parser memory=(\d+)", result.stderr)
    aliases_match = re.search(r"aliases=(\d+)", result.stderr)
    elapsed_match = re.search(r"elapsed=([0-9.]+)", result.stdout)

    throughput = float(throughput_match.group(1)) if throughput_match else 0.0
    memory_bytes = int(memory_match.group(1)) if memory_match else 0
    return {
        "name": workload["name"],
        "packet_count": int(workload["packet_count"]),
        "payload_size": int(workload["payload_size"]),
        "feed_chunk_size": int(workload["chunk_size"]),
        "wire_bytes": int(bytes_match.group(1)) if bytes_match else 0,
        "packets_received": int(packets_match.group(1)) if packets_match else 0,
        "packets_expected": int(packets_match.group(2)) if packets_match else 0,
        "parse_seconds": float(elapsed_match.group(1)) if elapsed_match else 0.0,
        "subprocess_wall_seconds": round(wall_seconds, 6),
        "throughput_mb_s": round(throughput, 1),
        "parser_memory_bytes": memory_bytes,
        "alias_count": int(aliases_match.group(1)) if aliases_match else 0,
        "speed_gate_pass": throughput >= SPEED_LIMIT_MB_S,
        "memory_gate_pass": memory_bytes <= MEMORY_LIMIT_BYTES,
    }


def run_python_reference() -> dict[str, object]:
    """Smaller oracle benchmark for the rich pure-Python object API."""
    sys.path.insert(0, str(ROOT / "src"))
    from mqtt5_publish import PublishStreamParser, encode_vbi

    def packet(index: int) -> bytes:
        topic = f"iot/devices/device-{index % 16}/telemetry".encode()
        body = len(topic).to_bytes(2, "big") + topic + (index + 1).to_bytes(2, "big")
        properties = bytearray(
            bytes([1, 1, 3]) + len(b"application/json").to_bytes(2, "big") + b"application/json"
        )
        properties += bytes([0x23]) + (index % 16 + 1).to_bytes(2, "big")
        payload = f'{{"i":{index},"v":"ok"}}'.encode()
        body += encode_vbi(len(properties)) + properties + payload
        return bytes([0x32]) + encode_vbi(len(body)) + body

    count = 20_000
    stream = b"".join(packet(index) for index in range(count))
    parser = PublishStreamParser(topic_alias_maximum=16)
    started = time.perf_counter()
    messages = parser.parse_all(stream)
    elapsed = time.perf_counter() - started
    return {
        "name": "python_rich_object_reference",
        "packet_count": count,
        "wire_bytes": len(stream),
        "packets_received": len(messages),
        "parse_seconds": round(elapsed, 6),
        "throughput_mb_s": round(len(stream) / 1_000_000 / elapsed, 1),
        "note": "Readable reference API; the C core is the performance gate.",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", type=Path, help="write JSON report to this path")
    parser.add_argument("--include-python-reference", action="store_true")
    args = parser.parse_args()

    ensure_native_benchmark()
    results = [run_native_workload(workload) for workload in WORKLOADS]
    report: dict[str, object] = {
        "speed_limit_mb_s": SPEED_LIMIT_MB_S,
        "memory_limit_bytes": MEMORY_LIMIT_BYTES,
        "all_speed_gates_pass": all(item["speed_gate_pass"] for item in results),
        "all_memory_gates_pass": all(item["memory_gate_pass"] for item in results),
        "native_core": "native/mqtt5_publish.c",
        "workloads": results,
    }
    if args.include_python_reference:
        report["python_reference"] = run_python_reference()

    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.write is not None:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(text + "\n", encoding="utf-8")

    return 0 if report["all_speed_gates_pass"] and report["all_memory_gates_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
