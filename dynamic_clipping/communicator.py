"""Deterministic single-machine simulation of the collectives used by the
clipping module, with byte and participation accounting.

The gradient itself stays sharded (ZeRO-style): the clipping module only ever
moves statistics.  All payloads are float64 (8 bytes) on the wire.

Cost model (total bytes moved on the wire per collective):

- ``all_gather`` of a v-float vector per shard among S shards:
  every shard sends its vector to every other shard -> S*(S-1)*v*8 bytes.
- ``all_reduce`` of a v-float vector: reduce-to-root plus broadcast ->
  2*(S-1)*v*8 bytes.  The reduction sums in shard-index order with
  ``math.fsum`` so the result is deterministic and reproducible.

Every collective records which shards participated, so a caller can audit
that empty or zero-norm shards were never skipped.
"""

from __future__ import annotations

import math
from typing import List, Sequence, Tuple

FLOAT_BYTES = 8


class SimulatedCommunicator:
    def __init__(self, num_shards: int) -> None:
        if num_shards < 1:
            raise ValueError("num_shards must be >= 1")
        self.num_shards = num_shards
        self.bytes_transferred = 0
        self.rounds = 0
        # (collective name, step index, participating shard ids)
        self.participation: List[Tuple[str, int, Tuple[int, ...]]] = []

    def _log(self, name: str, step: int, shard_ids, nbytes: int) -> None:
        self.bytes_transferred += nbytes
        self.rounds += 1
        self.participation.append((name, step, tuple(shard_ids)))

    def all_gather(self, vectors: List[Sequence[float]], step: int) -> List[List[float]]:
        """Everyone sends everyone their vector; returns all vectors in
        shard-index order (identical view on every shard)."""
        if len(vectors) != self.num_shards:
            raise ValueError("every shard must participate")
        width = len(vectors[0]) if vectors else 0
        self._log("all_gather", step, range(self.num_shards),
                  self.num_shards * (self.num_shards - 1) * width * FLOAT_BYTES)
        return [list(v) for v in vectors]

    def all_reduce(self, vectors: List[Sequence[float]], step: int) -> List[float]:
        """Sum vectors element-wise (shard-index order); every shard receives
        the same result."""
        if len(vectors) != self.num_shards:
            raise ValueError("every shard must participate")
        width = len(vectors[0]) if vectors else 0
        self._log("all_reduce", step, range(self.num_shards),
                  2 * (self.num_shards - 1) * width * FLOAT_BYTES)
        return [math.fsum(vec[i] for vec in vectors) for i in range(width)]
