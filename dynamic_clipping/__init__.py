"""Dynamic gradient clipping over sharded gradients.

Two interchangeable implementations share one numerical core:

- :class:`dynamic_clipping.reference.ReferenceClipper` -- baseline that
  all-gathers per-shard statistics every step.
- :class:`dynamic_clipping.optimized.OptimizedClipper` -- communication
  optimized variant that fuses the two sufficient statistics into a single
  all-reduce and recomputes the clip scale locally on every shard.

Both produce bit-identical parameter trajectories by construction.
"""

from .core import ClipperBase, DynamicThreshold, ShardStats, StepResult
from .reference import ReferenceClipper
from .optimized import OptimizedClipper

__all__ = [
    "ClipperBase",
    "DynamicThreshold",
    "ShardStats",
    "StepResult",
    "ReferenceClipper",
    "OptimizedClipper",
]
