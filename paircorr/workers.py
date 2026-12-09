"""Multi-worker sharding and canonical merge.

Each worker builds an independent :class:`~paircorr.core.CorrelationAccumulator`
over one shard and returns its canonical binary snapshot.  The parent merges
snapshots in shard-id order, so results are independent of process completion
order.  ``workers=1`` (or a single shard) runs entirely in-process.
"""

from __future__ import annotations

import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Optional, Sequence

from .core import CorrelationAccumulator, CorrelationReport, Row, split_shards


def _infer_variables(rows: Sequence[Row]) -> list[str]:
    for row in rows:
        if isinstance(row, dict):
            return [str(key) for key in row.keys()]
        return [f"v{i}" for i in range(len(row))]
    return ["v0"]


def _worker_build(payload: tuple[Any, ...]) -> tuple[int, bytes, int, int]:
    shard_id, variables, missing_values, backend, chunk = payload
    acc = CorrelationAccumulator(
        list(variables),
        missing_values=tuple(missing_values),
        backend=backend,
    )
    acc.update_batch(chunk)
    return shard_id, acc.to_bytes(), acc.total_rows, acc.missing_cells


def run_shards_acc(
    rows: Sequence[Row],
    variables: Optional[Sequence[str]] = None,
    *,
    workers: int = 2,
    shard_count: Optional[int] = None,
    missing_values: Sequence[float] = (),
    backend: Optional[str] = None,
    mp_context: Optional[str] = "fork",
) -> CorrelationAccumulator:
    """Process rows across ``workers`` processes and return the merged acc."""
    rows = list(rows)
    names = list(variables) if variables is not None else _infer_variables(rows)
    n_shards = shard_count or max(1, int(workers))
    shards = split_shards(rows, n_shards)

    if workers <= 1 or len(shards) <= 1:
        acc = CorrelationAccumulator(
            names, missing_values=missing_values, backend=backend
        )
        acc.update_batch(rows)
        return acc

    payloads = [
        (shard_id, tuple(names), tuple(missing_values), backend, chunk)
        for shard_id, chunk in enumerate(shards)
    ]
    ctx = mp.get_context(mp_context) if mp_context else None
    with ProcessPoolExecutor(max_workers=int(workers), mp_context=ctx) as pool:
        futures = [pool.submit(_worker_build, payload) for payload in payloads]
        indexed = [future.result() for future in futures]

    # Canonical merge order: shard id, never completion order.
    indexed.sort(key=lambda item: item[0])
    merged = CorrelationAccumulator(
        names, missing_values=missing_values, backend=backend
    )
    for _shard_id, blob, shard_rows, shard_missing in indexed:
        shard_acc = CorrelationAccumulator.from_bytes(
            blob, variables=names, backend=backend
        )
        merged.merge(shard_acc)
        # Snapshot blobs carry sufficient statistics, not ingestion counters;
        # restore the row/missing accounting reported by each worker.
        merged._total_rows += shard_rows
        merged._missing_cells += shard_missing
    return merged


def run_shards(
    rows: Sequence[Row],
    variables: Optional[Sequence[str]] = None,
    *,
    workers: int = 2,
    shard_count: Optional[int] = None,
    missing_values: Sequence[float] = (),
    backend: Optional[str] = None,
    mp_context: Optional[str] = "fork",
) -> CorrelationReport:
    """Multi-worker sharded run returning the merged :class:`CorrelationReport`."""
    return run_shards_acc(
        rows,
        variables,
        workers=workers,
        shard_count=shard_count,
        missing_values=missing_values,
        backend=backend,
        mp_context=mp_context,
    ).report()
