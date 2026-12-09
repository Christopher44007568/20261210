"""Optional native acceleration with pure-Python fallback."""

from .flat import flat_columns
from .loader import (
    FlatBlockResult,
    decode_flat_block,
    find_sync,
    native_available,
)

__all__ = [
    "flat_columns",
    "FlatBlockResult",
    "decode_flat_block",
    "find_sync",
    "native_available",
]
