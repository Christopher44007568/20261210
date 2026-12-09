"""Canonical, worker-topology-independent random stream addressing.

A conventional global RNG is awkward for sharded/parallel execution: changing
the number of shards or workers can change how many draws each worker consumes.
Here permutation ``index`` owns a deterministic stream.  The seed for that
stream is a pure function of the run seed and the canonical permutation index.
Shards only view disjoint index ranges; they never share mutable RNG state.
"""

from __future__ import annotations

import hashlib
import random

MASK64 = (1 << 64) - 1
GOLDEN64 = 0x9E3779B97F4A7C15
INDEX_DOMAIN = 0x50_45_52_4D_55_54_31  # ASCII "PERMUT1"


def normalize_seed(seed: int | str | bytes | bytearray) -> int:
    """Return a stable unsigned 64-bit seed for integer or textual seeds."""
    if isinstance(seed, bool):
        return int(seed) & MASK64
    if isinstance(seed, int):
        return seed & MASK64
    if isinstance(seed, str):
        raw = seed.encode("utf-8")
    elif isinstance(seed, (bytes, bytearray)):
        raw = bytes(seed)
    else:
        raise TypeError(f"seed must be an int, str, bytes, or bytearray, got {type(seed).__name__}")
    digest = hashlib.blake2b(raw, digest_size=8, person=b"permtest").digest()
    return int.from_bytes(digest, "little", signed=False)


def splitmix64(value: int) -> int:
    """SplitMix64 finalizer used to derive well-mixed per-index seeds."""
    state = (value + GOLDEN64) & MASK64
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
    return z ^ (z >> 31)


def index_seed(run_seed: int | str | bytes | bytearray, permutation_index: int) -> int:
    """Derive the fixed MT seed for one canonical permutation index."""
    if permutation_index < 0:
        raise ValueError("permutation_index must be non-negative")
    base = normalize_seed(run_seed)
    key = (base ^ splitmix64(permutation_index + INDEX_DOMAIN)) & MASK64
    return splitmix64(key)


def permutation_rng(run_seed: int | str | bytes | bytearray, permutation_index: int) -> random.Random:
    """Create the deterministic RNG responsible for one permutation index."""
    return random.Random(index_seed(run_seed, permutation_index))
