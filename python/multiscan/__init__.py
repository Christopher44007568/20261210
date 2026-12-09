"""multiscan — compact high-throughput multi-pattern text scanner.

Public Python entry point::

    from multiscan import Scanner, reference_scan, Hit

    sc = Scanner([b"abc", (b"ABC", "i"), b"a"])
    hits = sc.scan(b"xAbCabc")
    # hits are canonical (start asc, length desc, pid asc)
"""
from .api import Hit, Scanner, scan
from .reference import (
    INSENSITIVE,
    SENSITIVE,
    canonical_sort,
    normalize_patterns,
    reference_scan,
    to_bytes,
)
from ._native import version as native_version

__all__ = [
    "Scanner",
    "Hit",
    "scan",
    "reference_scan",
    "normalize_patterns",
    "canonical_sort",
    "to_bytes",
    "SENSITIVE",
    "INSENSITIVE",
    "__version__",
    "native_version",
]

__version__ = "1.0.0"
