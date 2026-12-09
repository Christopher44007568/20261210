"""Deterministic, coordinate-addressed pseudo-randomness.

The updater never carries a mutable RNG stream or a per-element random cache:
the random word for element ``index`` at optimizer step ``step`` is a pure
function of ``(seed, step, index, domain)`` via SplitMix64.  This gives:

* bitwise identical reruns with the same seed;
* identical random assignments regardless of shard count, shard partition
  (block/strided) or shard execution order;
* exact recovery after power loss because the only stream position is the
  persisted global step;
* zero per-element auxiliary state (well under the 20% state budget).

The C kernel in ``native/sr_kernel.c`` implements the same key derivation and
must agree bit-for-bit with :func:`counter_word`.
"""

from __future__ import annotations

from .format import MASK64

GOLDEN1 = 0x9E3779B97F4A7C15
GOLDEN2 = 0xBF58476D1CE4E5B9
GOLDEN3 = 0x94D049BB133111EB


def splitmix64(x: int) -> int:
    """SplitMix64 finalizer with 64-bit wraparound."""
    x = (x + GOLDEN1) & MASK64
    x = ((x ^ (x >> 30)) * GOLDEN2) & MASK64
    x = ((x ^ (x >> 27)) * GOLDEN3) & MASK64
    return x ^ (x >> 31)


def counter_word(seed: int, step: int, index: int, domain: int = 0) -> int:
    """Return the deterministic 64-bit random word for one coordinate."""
    key = (
        (int(seed) & MASK64)
        ^ ((int(step) * GOLDEN1) & MASK64)
        ^ ((int(index) * GOLDEN2) & MASK64)
        ^ ((int(domain) * GOLDEN3) & MASK64)
    ) & MASK64
    return splitmix64(key)


def seeded_unit_stream(seed: int, count: int):
    """Yield ``count`` deterministic uniform floats in [0, 1) (test helper)."""
    for i in range(count):
        yield (counter_word(seed, 0, i) >> 11) * (1.0 / (1 << 53))
