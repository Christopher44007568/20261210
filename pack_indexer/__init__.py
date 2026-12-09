"""High-throughput Git pack indexer and delta-chain recovery."""

from .cli import main
from .errors import (
    ChainIntegrityError,
    ChecksumError,
    DependencyError,
    DuplicateObjectError,
    PackFormatError,
    PackIndexerError,
)
from .repository import IndexReport, PackIndexer, index_pack, index_repository

__version__ = "1.0.0"

__all__ = [
    "ChainIntegrityError",
    "ChecksumError",
    "DependencyError",
    "DuplicateObjectError",
    "IndexReport",
    "PackFormatError",
    "PackIndexer",
    "PackIndexerError",
    "index_pack",
    "index_repository",
    "main",
]
