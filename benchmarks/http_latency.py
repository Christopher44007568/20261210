#!/usr/bin/env python3
from __future__ import annotations

import http.client
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paged_kv_service import KVConfig, PagedKVService
from paged_kv_service.acceptance import percentile, shared_prefix
from paged_kv_service.server import create_server


def post_json(port: int, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    payload = json.dumps(body).encode("utf-8")
    started = time.perf_counter()
    connection.request(
        "POST",
        path,
        body=payload,
        headers={"Content-Type": "application/json"},
    )
    response = connection.getresponse()
    raw = response.read()
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    connection.close()
    if response.status >= 400:
        raise RuntimeError(f"HTTP {response.status}: {raw.decode('utf-8')}")
    result = json.loads(raw.decode("utf-8"))
    result["_client_wall_ms"] = elapsed_ms
    return result


def main() -> int:
    config = KVConfig(
        page_tokens=16,
        kv_heads=4,
        head_dim=16,
        vocab_size=128,
        seed=8675309,
        max_new_tokens=100,
    )
    service = PagedKVService(config)
    prefix = shared_prefix(64, config.vocab_size, seed=13579)
    request_ids: List[str] = []
    for index in range(16):
        suffix_length = 16 + (index % 24)
        tokens = prefix + [
            (index * 3 + offset) % config.vocab_size for offset in range(suffix_length)
        ]
        request_id = f"http-lat-{index:03d}"
        service.submit(tokens, request_id=request_id, max_new_tokens=100)
        request_ids.append(request_id)

    server = create_server(service, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    samples: List[float] = []
    batch_sizes = [1, 2, 3, 5, 8, 12, 16, 20, 24, 32]
    try:
        for round_index in range(24):
            size = min(batch_sizes[round_index % len(batch_sizes)], len(request_ids))
            start = (round_index * 5) % len(request_ids)
            selected = [
                request_ids[(start + offset) % len(request_ids)]
                for offset in range(size)
            ]
            result = post_json(port, "/v1/batches/step", {"request_ids": selected})
            samples.append(float(result["_client_wall_ms"]))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    report = {
        "http_batch_samples": len(samples),
        "http_batch_p50_ms": percentile(samples, 50),
        "http_batch_p95_ms": percentile(samples, 95),
        "http_batch_max_ms": max(samples),
        "limit_ms": 120.0,
        "passed": percentile(samples, 95) < 120.0,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
