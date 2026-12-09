#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paged_kv_service import KVConfig, PagedKVService


def main() -> int:
    config = KVConfig(
        page_tokens=8,
        kv_heads=2,
        head_dim=8,
        vocab_size=64,
        seed=20261210,
        max_new_tokens=4,
        max_batch_size=8,
    )
    service = PagedKVService(config)
    prefix = [(index * 7 + 3) % config.vocab_size for index in range(32)]
    request_ids: list[str] = []

    for index in range(4):
        tokens = prefix + [10 + index, 20 + index, 30 + index]
        request_id = f"demo-{index}"
        snapshot = service.submit(tokens, request_id=request_id)
        request_ids.append(request_id)
        print(
            f"submit {request_id}: pages={snapshot.page_count} "
            f"shared_prefix_blocks={snapshot.matched_prefix_blocks}"
        )

    for round_index in range(config.max_new_tokens):
        result = service.step(request_ids)
        print(
            f"step {round_index + 1}: tokens={result.tokens_by_id} "
            f"elapsed={result.elapsed_ms:.3f}ms"
        )

    stats = service.cache_stats()
    print("stats:", stats)
    for request_id in request_ids:
        report = service.release(request_id)
        print(f"release {request_id}: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
