"""Deterministic per-sample random semantics.

Every sample owns an RNG derived from the base seed and its global sample
index.  The augmentation pipeline draws random numbers in a fixed order, so
the result for sample ``i`` depends only on ``(base_seed, i)`` -- never on
worker scheduling, process count or arrival order.
"""

from __future__ import annotations

import numpy as np


def sample_rng(base_seed: int, sample_index: int) -> np.random.Generator:
    """Return the numpy Generator bound to one (base_seed, index) pair."""
    seed_seq = np.random.SeedSequence([int(base_seed), int(sample_index)])
    return np.random.default_rng(seed_seq)
