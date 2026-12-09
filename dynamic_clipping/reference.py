"""Baseline clipper: all-gathers per-shard statistics every step.

Each shard broadcasts its ``(sumsq, count)`` pair to all others and combines
them locally.  This is the straightforward implementation; its communication
is O(S^2) floats per step.
"""

from __future__ import annotations

from typing import List, Tuple

from .core import ClipperBase, ShardStats, combine_ordered


class ReferenceClipper(ClipperBase):
    def _reduce_stats(self, stats: List[ShardStats]) -> Tuple[float, int]:
        gathered = self.comm.all_gather(
            [[s.sumsq, float(s.count)] for s in stats], step=self.step_index
        )
        return combine_ordered([(row[0], row[1]) for row in gathered])
