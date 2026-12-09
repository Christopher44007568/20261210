"""Independent paged KV inference service with prefix sharing."""

from .config import KVConfig
from .errors import (
    PagedKVError,
    PageIntegrityError,
    RequestNotActiveError,
    UnknownRequestError,
    InvalidTokenError,
)
from .model import DeterministicAttentionModel
from .pages import KVPage, PageMapping, PagePool
from .prefix import PageKey, PrefixRegistry
from .service import BatchStepResult, PagedKVService, RequestSnapshot
from .acceptance import AcceptanceReport, run_acceptance

__version__ = "0.1.0"

__all__ = [
    "KVConfig",
    "PagedKVError",
    "PageIntegrityError",
    "RequestNotActiveError",
    "UnknownRequestError",
    "InvalidTokenError",
    "DeterministicAttentionModel",
    "KVPage",
    "PageMapping",
    "PagePool",
    "PageKey",
    "PrefixRegistry",
    "BatchStepResult",
    "PagedKVService",
    "RequestSnapshot",
    "AcceptanceReport",
    "run_acceptance",
    "__version__",
]
