"""Elias-Fano monotone inverted table component."""

from .core import (
    EliasFano,
    EliasFanoBuilder,
    choose_low_bits,
    coerce_u64,
    merge,
    merge_all,
    merge_adjacent,
)

__all__ = [
    "EliasFano",
    "EliasFanoBuilder",
    "choose_low_bits",
    "coerce_u64",
    "merge",
    "merge_all",
    "merge_adjacent",
]

__version__ = "1.0.0"
