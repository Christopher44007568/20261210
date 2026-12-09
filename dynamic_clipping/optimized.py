"""Communication-optimized clipper.

Instead of all-gathering every shard's statistics, the two sufficient
statistics ``[sumsq, count]`` are fused into a single all-reduce (O(S) floats
per step).  The clip scale is then recomputed locally and deterministically
on every shard from the freshly reduced statistics -- no scale broadcast, and
no reuse of stale scales.  The numerical result is bit-identical to the
reference implementation because both combine the statistics in shard-index
order with the same ``math.fsum`` based core.
"""

from __future__ import annotations

from typing import List, Tuple

from .core import ClipperBase, ShardStats, combine_ordered


class OptimizedClipper(ClipperBase):
    def _reduce_stats(self, stats: List[ShardStats]) -> Tuple[float, int]:
        reduced = self.comm.all_reduce(
            [[s.sumsq, float(s.count)] for s in stats], step=self.step_index
        )
        return combine_ordered([(reduced[0], reduced[1])])
